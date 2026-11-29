"""Integration tests for Orchestrator using deterministic test tools (not real AI/GitHub)."""

from __future__ import annotations

import time
from pathlib import Path

from pr_guardian.agent.cancellation import CancellationController
from pr_guardian.agent.errors import TransientToolError
from pr_guardian.agent.orchestrator import Orchestrator
from pr_guardian.agent.states import RunState
from pr_guardian.agent.tools import (
    AnalyzeFailureInput,
    AnalyzeFailureOutput,
    FetchCILogsInput,
    FetchCILogsOutput,
    FetchPRContextInput,
    FetchPRContextOutput,
    PostPRCommentInput,
    PostPRCommentOutput,
    ProposePatchInput,
    ProposePatchOutput,
    RegisteredTool,
    RunSandboxTestsInput,
    RunSandboxTestsOutput,
    ToolRegistry,
)
from pr_guardian.agent.tracing import TraceLogger
from pr_guardian.config import Settings
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.storage.database import Database, RunRepository
from pr_guardian.storage.queue import JobQueue


def _build_orchestrator(
    tmp_path: Path,
    *,
    fail_baseline: bool = True,
    transient_failures_before_success: int = 0,
    always_fail_transient: bool = False,
    slow_test_seconds: float = 0.0,
    max_run_duration_seconds: float = 30.0,
    max_patch_retries: int = 2,
    max_step_retries: int = 1,
    allow_writes: bool = False,
) -> tuple[Orchestrator, RunRepository, JobQueue, CancellationController, TraceLogger]:
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        GITHUB_TOKEN="ghp_testsecretvalue123456789012345",
        DATABASE_PATH=tmp_path / "test.db",
        TRACES_DIR=tmp_path / "traces",
        MAX_RUN_DURATION_SECONDS=max_run_duration_seconds,
        MAX_PATCH_RETRIES=max_patch_retries,
        MAX_STEP_RETRIES=max_step_retries,
        ALLOW_GITHUB_WRITE_ACTIONS=allow_writes,
    )
    db = Database(settings.database_path)
    repo = RunRepository(db)
    queue = JobQueue(db)
    policy = PolicyEngine(settings)
    cancellation = CancellationController(initial_kill_switch=settings.kill_switch)
    tracer = TraceLogger(settings.traces_dir, secrets=settings.configured_secrets())
    registry = ToolRegistry(settings, policy)

    state_counters = {"fetch_attempts": 0}

    def fake_fetch_pr(inp: FetchPRContextInput) -> FetchPRContextOutput:
        state_counters["fetch_attempts"] += 1
        if always_fail_transient or state_counters["fetch_attempts"] <= transient_failures_before_success:
            raise TransientToolError(f"Transient network blip with token {settings.github_token}")
        return FetchPRContextOutput(
            title="Fix off-by-one bug",
            body_untrusted="Fixes #1",
            diff_untrusted="--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-return n\n+return n + 1\n",
            changed_files=["app.py"],
        )

    def fake_fetch_ci(inp: FetchCILogsInput) -> FetchCILogsOutput:
        return FetchCILogsOutput(failed_checks=["pytest"], logs_untrusted="AssertionError: 1 != 2")

    def fake_sandbox(inp: RunSandboxTestsInput) -> RunSandboxTestsOutput:
        if slow_test_seconds > 0:
            time.sleep(slow_test_seconds)
        if inp.patch_diff:
            return RunSandboxTestsOutput(exit_code=0, stdout="1 passed", stderr="", duration_ms=12)
        return RunSandboxTestsOutput(
            exit_code=1 if fail_baseline else 0,
            stdout="1 failed" if fail_baseline else "1 passed",
            stderr="",
            duration_ms=15,
        )

    def fake_analyze(inp: AnalyzeFailureInput) -> AnalyzeFailureOutput:
        return AnalyzeFailureOutput(
            root_cause_summary="Off-by-one return value in app.py",
            suspected_files=["app.py"],
            needs_patch=True,
            tokens_used=150,
        )

    def fake_patch(inp: ProposePatchInput) -> ProposePatchOutput:
        return ProposePatchOutput(
            patch_diff="--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-return n + 1\n+return n + 2\n",
            rationale="Adjust return value",
            tokens_used=200,
        )

    def fake_comment(inp: PostPRCommentInput) -> PostPRCommentOutput:
        return PostPRCommentOutput(posted=True, comment_url="https://github.com/owner/test-repo/pull/1#issuecomment-1")

    registry.register(RegisteredTool("fetch_pr_context", FetchPRContextInput, FetchPRContextOutput, fake_fetch_pr))
    registry.register(RegisteredTool("fetch_ci_logs", FetchCILogsInput, FetchCILogsOutput, fake_fetch_ci))
    registry.register(RegisteredTool("run_sandbox_tests", RunSandboxTestsInput, RunSandboxTestsOutput, fake_sandbox, is_sandboxed=True))
    registry.register(RegisteredTool("analyze_failure", AnalyzeFailureInput, AnalyzeFailureOutput, fake_analyze, uses_model=True))
    registry.register(RegisteredTool("propose_patch", ProposePatchInput, ProposePatchOutput, fake_patch, uses_model=True))
    registry.register(RegisteredTool("post_pr_comment", PostPRCommentInput, PostPRCommentOutput, fake_comment, is_external_write=True))

    orch = Orchestrator(
        settings=settings,
        repo=repo,
        queue=queue,
        policy=policy,
        tools=registry,
        tracer=tracer,
        cancellation=cancellation,
    )
    return orch, repo, queue, cancellation, tracer


def test_happy_path_patch_and_trace_redaction(tmp_path: Path) -> None:
    orch, repo, queue, _, tracer = _build_orchestrator(tmp_path, transient_failures_before_success=1)
    run = repo.create_run(
        repo="owner/test-repo",
        pr_number=1,
        head_sha="abc1234",
        base_branch="main",
        head_branch="pr-guardian/fix-1",
        input_ref="test_harness",
    )
    job = queue.enqueue(run_id=run.run_id, repo=run.repo, pr_number=1, head_sha="abc1234")
    final_run = orch.execute_run(run.run_id, job_id=job.job_id)

    assert final_run.state == RunState.COMPLETED
    assert final_run.model_calls == 2
    assert final_run.model_tokens == 350
    assert "verified exit=0" in (final_run.final_summary or "")

    trace_file = tracer.trace_path(run.run_id)
    assert trace_file.exists()
    raw_trace = trace_file.read_text(encoding="utf-8")
    assert "ghp_testsecretvalue" not in raw_trace
    assert "[REDACTED]" in raw_trace


def test_retry_exhaustion_escalates(tmp_path: Path) -> None:
    orch, repo, queue, _, _ = _build_orchestrator(tmp_path, always_fail_transient=True, max_step_retries=1)
    run = repo.create_run(
        repo="owner/test-repo",
        pr_number=2,
        head_sha="def5678",
        base_branch="main",
        head_branch="fix/2",
        input_ref="test_harness",
    )
    job = queue.enqueue(run_id=run.run_id, repo=run.repo, pr_number=2, head_sha="def5678")
    final_run = orch.execute_run(run.run_id, job_id=job.job_id)

    assert final_run.state == RunState.ESCALATED
    assert "failed after 2 attempts" in (final_run.error_message or "")


def test_timeout_handling_escalates(tmp_path: Path) -> None:
    orch, repo, queue, _, _ = _build_orchestrator(
        tmp_path,
        slow_test_seconds=0.3,
        max_run_duration_seconds=1.1,  # allow 1.1s, but with multiple sleeps or set >1.0s
    )
    # Force elapsed check to trigger by making slow_test_seconds > max_run_duration_seconds
    orch._settings.max_run_duration_seconds = 0.05  # type: ignore[misc]
    run = repo.create_run(
        repo="owner/test-repo",
        pr_number=3,
        head_sha="1112223",
        base_branch="main",
        head_branch="fix/3",
        input_ref="test_harness",
    )
    final_run = orch.execute_run(run.run_id)
    assert final_run.state == RunState.ESCALATED
    assert "exceeded max" in (final_run.error_message or "")


def test_cancellation_via_kill_switch(tmp_path: Path) -> None:
    orch, repo, _, cancellation, _ = _build_orchestrator(tmp_path)
    cancellation.set_kill_switch(True)

    run = repo.create_run(
        repo="owner/test-repo",
        pr_number=4,
        head_sha="4445556",
        base_branch="main",
        head_branch="fix/4",
        input_ref="test_harness",
    )
    final_run = orch.execute_run(run.run_id)
    assert final_run.state == RunState.CANCELLED
    assert "kill switch" in (final_run.error_message or "").lower()
