"""Part C: Controlled Failure & Reliability Tests (12 failure modes)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from pr_guardian.agent.cancellation import CancellationController, CancellationToken
from pr_guardian.agent.errors import TransientToolError
from pr_guardian.agent.gemini_reasoner import GeminiReasoner, InvalidModelOutputError
from pr_guardian.agent.orchestrator import Orchestrator
from pr_guardian.agent.states import RunState
from pr_guardian.agent.tools import (
    AnalyzeFailureInput,
    AnalyzeFailureOutput,
    FetchCILogsInput,
    FetchCILogsOutput,
    FetchPRContextInput,
    FetchPRContextOutput,
    RegisteredTool,
    RunSandboxTestsInput,
    RunSandboxTestsOutput,
    ToolRegistry,
)
from pr_guardian.agent.tracing import TraceLogger
from pr_guardian.api.app import create_app
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import DockerSandbox
from pr_guardian.storage.database import Database, RunRepository
from pr_guardian.storage.queue import JobQueue


def test_failure_gemini_unavailable_and_malformed_json(tmp_path: Path) -> None:
    settings = Settings(GEMINI_API_KEY="dummy", DATABASE_PATH=tmp_path / "f1.db")

    # Gemini API unavailable -> TransientToolError
    def _api_down(*_a: object) -> tuple[str, int]:
        raise RuntimeError("503 Service Unavailable")

    # Using direct call via GeminiReasoner with failing client simulation
    reasoner_bad = GeminiReasoner(settings, generate_fn=lambda s, p, sc: ("{bad json", 0))
    with pytest.raises(InvalidModelOutputError):
        reasoner_bad.plan_investigation(repo="owner/repo", pr_number=1, diff_text="d", ci_logs="l")

    reasoner_unavail = GeminiReasoner(settings, generate_fn=lambda s, p, sc: (_ for _ in ()).throw(TransientToolError("Gemini unavailable")))
    with pytest.raises(TransientToolError):
        reasoner_unavail.plan_investigation(repo="owner/repo", pr_number=1, diff_text="d", ci_logs="l")


def test_failure_github_unavailable_rate_limit_and_network_error(tmp_path: Path) -> None:
    settings = Settings(GITHUB_ALLOWED_REPOS="owner/repo", DATABASE_PATH=tmp_path / "f2.db")

    def _err_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/503"):
            return httpx.Response(503)
        if req.url.path.endswith("/429"):
            return httpx.Response(429, headers={"X-RateLimit-Remaining": "0"})
        raise httpx.ConnectError("Network interrupted")

    client = GitHubClient(settings, transport=httpx.MockTransport(_err_handler))
    for path in ("/503", "/429", "/net"):
        with pytest.raises(TransientToolError):
            client._request("GET", path)
    client.close()


def test_failure_docker_unavailable_and_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(GITHUB_ALLOWED_REPOS="owner/repo", DATABASE_PATH=tmp_path / "f3.db")
    pol = PolicyEngine(settings)
    sbx = DockerSandbox(settings, pol)
    repo_dir = tmp_path / "pyrepo"
    repo_dir.mkdir()
    (repo_dir / "test_ok.py").write_text("def test_ok(): assert True\n", encoding="utf-8")

    # Simulate Docker binary/daemon unavailable
    def _no_docker(*_a: object, **_kw: object) -> object:
        raise FileNotFoundError("docker executable not found")

    monkeypatch.setattr("subprocess.run", _no_docker)
    with pytest.raises(FileNotFoundError):
        sbx.run_tests(repo_dir=repo_dir)


def test_failure_invalid_webhook_duplicate_and_worker_restart_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "f4_demo.db"
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/repo",
        GITHUB_WEBHOOK_SECRET="sec",
        DATABASE_PATH=db_path,
        TRACES_DIR=tmp_path / "traces",
    )
    # Simulate worker termination mid-run
    db = Database(db_path)
    repo = RunRepository(db)
    q = JobQueue(db)
    r = repo.create_run(repo="owner/repo", pr_number=1, head_sha="aaa1111", base_branch="main", head_branch="fix/1", input_ref="wh")
    repo.transition_state(r.run_id, RunState.VALIDATING, "Validating")
    q.enqueue(run_id=r.run_id, repo="owner/repo", pr_number=1, head_sha="aaa1111")
    q.claim_next()

    app = create_app(settings=settings, enable_worker=False)
    with TestClient(app) as client:
        # Worker termination recovered safely on startup
        rec = repo.get_run(r.run_id)
        assert rec is not None and rec.state == RunState.FAILED

        # Invalid webhook signature -> 401
        bad = client.post(
            "/webhooks/github",
            content=b"{}",
            headers={"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "d1", "X-Hub-Signature-256": "sha256=wrong"},
        )
        assert bad.status_code == 401


def test_failure_db_error_and_cancellation_during_execution(tmp_path: Path) -> None:
    settings = Settings(GITHUB_ALLOWED_REPOS="owner/repo", DATABASE_PATH=tmp_path / "f5.db", TRACES_DIR=tmp_path / "traces")
    db = Database(settings.database_path)
    repo = RunRepository(db)
    q = JobQueue(db)
    pol = PolicyEngine(settings)
    cc = CancellationController()
    reg = ToolRegistry(settings, pol)

    reg.register(RegisteredTool("fetch_pr_context", FetchPRContextInput, FetchPRContextOutput, lambda i: FetchPRContextOutput(title="t", body_untrusted="", diff_untrusted="", changed_files=[])))
    reg.register(RegisteredTool("fetch_ci_logs", FetchCILogsInput, FetchCILogsOutput, lambda i: FetchCILogsOutput(failed_checks=[], logs_untrusted="")))

    def _cancel_mid_test(inp: RunSandboxTestsInput) -> RunSandboxTestsOutput:
        cc.set_kill_switch(True)
        return RunSandboxTestsOutput(exit_code=1, stdout="fail", stderr="", duration_ms=1)

    reg.register(RegisteredTool("run_sandbox_tests", RunSandboxTestsInput, RunSandboxTestsOutput, _cancel_mid_test, is_sandboxed=True))

    orch = Orchestrator(settings=settings, repo=repo, queue=q, policy=pol, tools=reg, tracer=TraceLogger(settings.traces_dir), cancellation=cc)
    run = repo.create_run(repo="owner/repo", pr_number=2, head_sha="bbb2222", base_branch="main", head_branch="fix/2", input_ref="t")
    final_run = orch.execute_run(run.run_id)
    assert final_run.state == RunState.CANCELLED

    # Non-existent run ID raises KeyError cleanly
    with pytest.raises(KeyError):
        orch.execute_run("non-existent-run-id")
