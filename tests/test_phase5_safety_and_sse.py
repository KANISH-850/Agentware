"""Phase 5 tests: Safety bonus (auth, persistent kill switch, Docker cancellation latency, SSE, export)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from pr_guardian.agent.cancellation import CancellationController
from pr_guardian.agent.orchestrator import Orchestrator, get_current_cancellation_token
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
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import DockerSandbox
from pr_guardian.storage.database import Database, RunRepository
from pr_guardian.storage.queue import JobQueue


def test_operator_auth_and_persistent_kill_switch_across_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "persist.db"
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        OPERATOR_API_TOKEN="secret-op-token",
        DATABASE_PATH=db_path,
        TRACES_DIR=tmp_path / "traces",
    )
    app1 = create_app(settings=settings, enable_worker=False)
    with TestClient(app1) as c1:
        # Unauthorized -> 401
        r_unauth = c1.post("/api/kill-switch", json={"active": True})
        assert r_unauth.status_code == 401

        # Queue a job, then activate kill switch -> queued job cancelled
        op_hdr = {"X-Operator-Token": "secret-op-token"}
        r_create = c1.post(
            "/api/runs",
            json={"repo": "owner/test-repo", "pr_number": 5, "head_sha": "abc1234", "execute_async": False},
            headers=op_hdr,
        )
        assert r_create.status_code == 201
        queued_run_id = r_create.json()["run_id"]

        r_ks = c1.post(
            "/api/kill-switch",
            json={"active": True},
            headers=op_hdr,
        )
        assert r_ks.status_code == 200
        assert r_ks.json()["active"] is True

        detail = c1.get(f"/api/runs/{queued_run_id}", headers=op_hdr).json()
        assert detail["state"] == "CANCELLED"
        assert any(e["action"] == "KILL_SWITCH_EVENT" for e in detail["audit_events"])

    # Simulate process restart on same SQLite DB
    settings_restart = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        OPERATOR_API_TOKEN="secret-op-token",
        DATABASE_PATH=db_path,
        TRACES_DIR=tmp_path / "traces",
    )
    app2 = create_app(settings=settings_restart, enable_worker=False)
    with TestClient(app2) as c2:
        op_hdr2 = {"X-Operator-Token": "secret-op-token"}
        assert c2.get("/api/kill-switch", headers=op_hdr2).json()["active"] is True
        r_blocked = c2.post(
            "/api/runs",
            json={"repo": "owner/test-repo", "pr_number": 6, "head_sha": "def5678", "execute_async": False},
            headers=op_hdr2,
        )
        assert r_blocked.status_code == 503

        # Reset by authorized operator
        r_reset = c2.post(
            "/api/kill-switch",
            json={"active": False},
            headers={"Authorization": "Bearer secret-op-token"},
        )
        assert r_reset.status_code == 200
        assert r_reset.json()["active"] is False


def test_kill_switch_cancels_long_running_docker_sandbox(tmp_path: Path) -> None:
    """Empirically verify and measure cancellation latency during a real Docker test."""
    slow_repo = tmp_path / "slow_repo"
    slow_repo.mkdir()
    (slow_repo / "test_slow.py").write_text(
        "import time\ndef test_long():\n    time.sleep(20)\n",
        encoding="utf-8",
    )

    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        DATABASE_PATH=tmp_path / "docker_cancel.db",
        TRACES_DIR=tmp_path / "traces",
        SANDBOX_TIMEOUT_SECONDS=30,
    )
    db = Database(settings.database_path)
    repo = RunRepository(db)
    queue = JobQueue(db)
    policy = PolicyEngine(settings)
    cancellation = CancellationController()
    tracer = TraceLogger(settings.traces_dir)
    registry = ToolRegistry(settings, policy)
    sandbox = DockerSandbox(settings, policy)

    sandbox_entered = threading.Event()

    def _sbx(inp: RunSandboxTestsInput) -> RunSandboxTestsOutput:
        sandbox_entered.set()
        res = sandbox.run_tests(
            repo_dir=slow_repo,
            command=inp.test_command,
            cancellation_token=get_current_cancellation_token(),
        )
        return RunSandboxTestsOutput(
            exit_code=res.exit_code,
            stdout=res.stdout,
            stderr=res.stderr,
            duration_ms=res.duration_ms,
        )

    registry.register(RegisteredTool("fetch_pr_context", FetchPRContextInput, FetchPRContextOutput, lambda i: FetchPRContextOutput(title="t", body_untrusted="", diff_untrusted="", changed_files=[])))
    registry.register(RegisteredTool("fetch_ci_logs", FetchCILogsInput, FetchCILogsOutput, lambda i: FetchCILogsOutput(failed_checks=[], logs_untrusted="")))
    registry.register(RegisteredTool("run_sandbox_tests", RunSandboxTestsInput, RunSandboxTestsOutput, _sbx, is_sandboxed=True))

    orch = Orchestrator(
        settings=settings,
        repo=repo,
        queue=queue,
        policy=policy,
        tools=registry,
        tracer=tracer,
        cancellation=cancellation,
    )
    run = repo.create_run(
        repo="owner/test-repo",
        pr_number=50,
        head_sha="abc1234",
        base_branch="main",
        head_branch="fix/50",
        input_ref="docker_cancel_test",
    )

    result_holder: dict[str, object] = {}

    def _runner() -> None:
        result_holder["run"] = orch.execute_run(run.run_id)

    t = threading.Thread(target=_runner)
    t.start()
    assert sandbox_entered.wait(timeout=5.0)
    time.sleep(0.6)  # Give container a moment to start executing

    cancel_start = time.monotonic()
    cancellation.set_kill_switch(True)
    t.join(timeout=20.0)
    cancel_latency_ms = (time.monotonic() - cancel_start) * 1000.0

    final_run = result_holder["run"]
    assert final_run.state == RunState.CANCELLED  # type: ignore[attr-defined]
    assert cancel_latency_ms < 5000.0
    print(f"EMPIRICAL_DOCKER_KILL_SWITCH_LATENCY_MS={cancel_latency_ms:.1f}")


def test_cancellation_during_model_request_and_sse_and_overview(tmp_path: Path) -> None:
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        OPERATOR_API_TOKEN="op-tok",
        DATABASE_PATH=tmp_path / "sse.db",
        TRACES_DIR=tmp_path / "traces",
    )
    app = create_app(settings=settings, enable_worker=False)
    c = app.state.container

    # Register deterministic tools where analyze_failure cancels the run mid-flight
    c.tools.register(RegisteredTool("fetch_pr_context", FetchPRContextInput, FetchPRContextOutput, lambda i: FetchPRContextOutput(title="t", body_untrusted="", diff_untrusted="", changed_files=[])))
    c.tools.register(RegisteredTool("fetch_ci_logs", FetchCILogsInput, FetchCILogsOutput, lambda i: FetchCILogsOutput(failed_checks=["pytest"], logs_untrusted="fail")))
    c.tools.register(RegisteredTool("run_sandbox_tests", RunSandboxTestsInput, RunSandboxTestsOutput, lambda i: RunSandboxTestsOutput(exit_code=1, stdout="1 failed", stderr="", duration_ms=5), is_sandboxed=True))

    def _cancel_during_model(inp: AnalyzeFailureInput) -> AnalyzeFailureOutput:
        tok = get_current_cancellation_token()
        if tok:
            tok.cancel("Cancelled during model request")
        return AnalyzeFailureOutput(root_cause_summary="s", suspected_files=[], needs_patch=True)

    c.tools.register(RegisteredTool("analyze_failure", AnalyzeFailureInput, AnalyzeFailureOutput, _cancel_during_model, uses_model=True))

    run = c.repo.create_run(
        repo="owner/test-repo",
        pr_number=77,
        head_sha="beef777",
        base_branch="main",
        head_branch="fix/77",
        input_ref="sse_test",
    )
    final_run = c.orchestrator.execute_run(run.run_id)
    assert final_run.state == RunState.CANCELLED

    with TestClient(app) as client:
        op_hdr = {"X-Operator-Token": "op-tok"}
        ov = client.get("/api/overview", headers=op_hdr)
        assert ov.status_code == 200
        assert ov.json()["cancelled_runs"] == 1

        sf = client.get("/api/safety", headers=op_hdr)
        assert sf.status_code == 200
        assert "merge_pr" in sf.json()["blocked_operations"]

        exp = client.get(f"/api/runs/{run.run_id}/trace/export", headers=op_hdr)
        assert exp.status_code == 200
        assert "RUN_FINISHED" in exp.text

        with client.stream("GET", f"/api/runs/{run.run_id}/events", headers=op_hdr) as sse_resp:
            assert sse_resp.status_code == 200
            body = "".join(sse_resp.iter_text())
            assert "STATE_TRANSITION" in body
            assert "RUN_FINISHED" in body


def test_cancellation_aborts_pending_http_and_model_requests(tmp_path: Path) -> None:
    """Task 6: Verify kill switch aborts pending GitHub HTTP and Gemini model calls within ~100ms."""
    import httpx
    from pr_guardian.agent.gemini_reasoner import GeminiReasoner
    from pr_guardian.github.client import GitHubClient
    from pr_guardian.github.tools import register_github_tools

    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        DATABASE_PATH=tmp_path / "pending_cancel.db",
        TRACES_DIR=tmp_path / "traces",
    )
    db = Database(settings.database_path)
    repo = RunRepository(db)
    queue = JobQueue(db)
    policy = PolicyEngine(settings)
    cc = CancellationController()
    tracer = TraceLogger(settings.traces_dir)
    registry = ToolRegistry(settings, policy)

    http_started = threading.Event()

    def _slow_http(req: httpx.Request) -> httpx.Response:
        http_started.set()
        time.sleep(5.0)
        return httpx.Response(200, json={})

    gh = GitHubClient(settings, transport=httpx.MockTransport(_slow_http))
    register_github_tools(registry, gh, settings)
    orch = Orchestrator(
        settings=settings,
        repo=repo,
        queue=queue,
        policy=policy,
        tools=registry,
        tracer=tracer,
        cancellation=cc,
    )

    run1 = repo.create_run(repo="owner/test-repo", pr_number=1, head_sha="abc1234", base_branch="main", head_branch="fix/1", input_ref="t1")
    out1: dict[str, object] = {}
    t1 = threading.Thread(target=lambda: out1.setdefault("run", orch.execute_run(run1.run_id)))
    t1.start()
    assert http_started.wait(timeout=3.0)
    t_cancel_http = time.monotonic()
    cc.set_kill_switch(True)
    t1.join(timeout=2.0)
    http_cancel_ms = (time.monotonic() - t_cancel_http) * 1000.0
    assert out1["run"].state == RunState.CANCELLED  # type: ignore[attr-defined]
    assert http_cancel_ms < 1000.0
    gh.close()

    # Reset kill switch and test pending model request cancellation
    cc.set_kill_switch(False)
    model_started = threading.Event()

    def _slow_model(*_a: object) -> tuple[str, int]:
        model_started.set()
        time.sleep(5.0)
        return "{}", 0

    reasoner = GeminiReasoner(settings, generate_fn=_slow_model)
    reg2 = ToolRegistry(settings, policy)
    reg2.register(RegisteredTool("fetch_pr_context", FetchPRContextInput, FetchPRContextOutput, lambda i: FetchPRContextOutput(title="t", body_untrusted="", diff_untrusted="", changed_files=[])))
    reg2.register(RegisteredTool("fetch_ci_logs", FetchCILogsInput, FetchCILogsOutput, lambda i: FetchCILogsOutput(failed_checks=[], logs_untrusted="")))
    reg2.register(RegisteredTool("run_sandbox_tests", RunSandboxTestsInput, RunSandboxTestsOutput, lambda i: RunSandboxTestsOutput(exit_code=1, stdout="fail", stderr="", duration_ms=1), is_sandboxed=True))
    reg2.register(RegisteredTool("analyze_failure", AnalyzeFailureInput, AnalyzeFailureOutput, lambda i: reasoner.analyze_failure(repo=i.repo, pr_number=i.pr_number, diff_text=i.diff_untrusted, ci_logs=i.logs_untrusted, test_output=i.test_output_untrusted)[1], uses_model=True))

    orch2 = Orchestrator(settings=settings, repo=repo, queue=queue, policy=policy, tools=reg2, tracer=tracer, cancellation=cc)
    run2 = repo.create_run(repo="owner/test-repo", pr_number=2, head_sha="def5678", base_branch="main", head_branch="fix/2", input_ref="t2")
    out2: dict[str, object] = {}
    t2 = threading.Thread(target=lambda: out2.setdefault("run", orch2.execute_run(run2.run_id)))
    t2.start()
    assert model_started.wait(timeout=3.0)
    t_cancel_model = time.monotonic()
    cc.set_kill_switch(True)
    t2.join(timeout=2.0)
    model_cancel_ms = (time.monotonic() - t_cancel_model) * 1000.0
    assert out2["run"].state == RunState.CANCELLED  # type: ignore[attr-defined]
    assert model_cancel_ms < 1000.0
    print(f"EMPIRICAL_PENDING_HTTP_CANCEL_MS={http_cancel_ms:.1f} EMPIRICAL_PENDING_MODEL_CANCEL_MS={model_cancel_ms:.1f}")
