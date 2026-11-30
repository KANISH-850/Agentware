"""State-machine agent orchestrator implementing Observe -> Plan -> Authorize -> Execute -> Evaluate."""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from pr_guardian.agent.cancellation import (
    CancellationController,
    CancellationToken,
    get_current_cancellation_token,
    reset_current_cancellation_token,
    set_current_cancellation_token,
)
from pr_guardian.agent.errors import (
    BudgetExhaustedError,
    PolicyViolationError,
    RetryPolicy,
    RunCancelledError,
    RunTimeoutError,
    TransientToolError,
)
from pr_guardian.agent.remediation import EvidenceGatedRemediationEngine, RemediationOutcome
from pr_guardian.agent.states import RunState, TERMINAL_STATES
from pr_guardian.agent.tools import (
    AnalyzeFailureOutput,
    FetchCILogsOutput,
    FetchPRContextOutput,
    PostPRCommentOutput,
    ProposePatchOutput,
    RunSandboxTestsOutput,
    ToolRegistry,
)
from pr_guardian.agent.tracing import TraceLogger
from pr_guardian.config import Settings
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.safety.redaction import redact_secrets, wrap_untrusted_content
from pr_guardian.sandbox.runner import DockerSandbox, SandboxResult
from pr_guardian.storage.database import RunRecord, RunRepository
from pr_guardian.storage.queue import JobQueue


@dataclass
class RunContext:
    """Ephemeral working memory for a single PR Guardian run."""

    run: RunRecord
    started_monotonic: float = field(default_factory=time.monotonic)
    step_count: int = 0
    patch_retries: int = 0
    model_calls: int = 0
    model_tokens: int = 0
    pr_context: FetchPRContextOutput | None = None
    ci_logs: FetchCILogsOutput | None = None
    baseline_tests: RunSandboxTestsOutput | None = None
    diagnosis: AnalyzeFailureOutput | None = None
    proposed_patch: ProposePatchOutput | None = None
    verification_tests: RunSandboxTestsOutput | None = None
    remediation_outcome: RemediationOutcome | None = None
    report_result: PostPRCommentOutput | None = None


class Orchestrator:
    """Autonomous finite-state-machine orchestrator with deterministic safety & budget enforcement."""

    def __init__(
        self,
        *,
        settings: Settings,
        repo: RunRepository,
        queue: JobQueue,
        policy: PolicyEngine,
        tools: ToolRegistry,
        tracer: TraceLogger,
        cancellation: CancellationController,
        remediation: EvidenceGatedRemediationEngine | None = None,
        workspace_resolver: Callable[[str, str], Path] | None = None,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._queue = queue
        self._policy = policy
        self._tools = tools
        self._tracer = tracer
        self._cancellation = cancellation
        self._remediation = remediation
        self._workspace_resolver = workspace_resolver
        self._step_retry_policy = RetryPolicy(max_retries=settings.max_step_retries)

    def recover_on_startup(self) -> dict[str, int | list[str]]:
        """Safely clean up stale RUNNING jobs and interrupted non-terminal runs on startup."""
        stale_jobs = self._queue.recover_stale_running_jobs()
        recovered_runs = self._repo.recover_interrupted_runs()
        for rid in recovered_runs:
            self._tracer.record(
                rid,
                "STARTUP_RECOVERY",
                {"action": "marked_failed", "reason": "Interrupted by process restart"},
            )
        return {"stale_jobs_recovered": stale_jobs, "interrupted_runs_recovered": recovered_runs}

    def execute_run(self, run_id: str, job_id: str | None = None) -> RunRecord:
        """Execute a run from RECEIVED through a terminal state."""
        run = self._repo.get_run(run_id)
        if run is None:
            raise KeyError(f"Run '{run_id}' not found")

        token = self._cancellation.create_token(run_id)
        cv_token = set_current_cancellation_token(token)
        ctx = RunContext(run=run)
        self._tracer.record(
            run_id,
            "RUN_STARTED",
            {"repo": run.repo, "pr_number": run.pr_number, "head_sha": run.head_sha},
        )

        try:
            while ctx.run.state not in TERMINAL_STATES:
                self._check_guards(ctx, token)
                next_state, rationale = self._plan_next_step(ctx)
                self._transition(ctx, next_state, rationale)

                if ctx.run.state in TERMINAL_STATES:
                    break

                self._execute_state(ctx, token)

        except RunCancelledError as exc:
            self._terminate(ctx, RunState.CANCELLED, f"Cancelled: {exc}", error=str(exc))
        except PolicyViolationError as exc:
            self._terminate(ctx, RunState.ESCALATED, f"Policy escalation: {exc}", error=str(exc))
        except (RunTimeoutError, BudgetExhaustedError) as exc:
            self._terminate(ctx, RunState.ESCALATED, f"Resource limit reached: {exc}", error=str(exc))
        except Exception as exc:
            safe_err = redact_secrets(str(exc), self._settings.configured_secrets())
            self._terminate(ctx, RunState.FAILED, f"Unhandled failure: {safe_err}", error=safe_err)
        finally:
            reset_current_cancellation_token(cv_token)
            self._cancellation.release_token(run_id)
            if job_id is not None:
                self._queue.mark_finished(job_id, ctx.run.state.value)
            self._tracer.record(
                run_id,
                "RUN_FINISHED",
                {
                    "final_state": ctx.run.state.value,
                    "step_count": ctx.step_count,
                    "patch_retries": ctx.patch_retries,
                    "model_calls": ctx.model_calls,
                    "model_tokens": ctx.model_tokens,
                    "final_summary": ctx.run.final_summary,
                    "error_message": ctx.run.error_message,
                },
            )

        return ctx.run

    def _check_guards(self, ctx: RunContext, token: CancellationToken) -> None:
        if self._cancellation.kill_switch_active or self._settings.kill_switch:
            raise RunCancelledError("Global kill switch is active")
        if token.is_cancelled:
            raise RunCancelledError(token.reason or "Run cancelled")
        elapsed = time.monotonic() - ctx.started_monotonic
        if elapsed > self._settings.max_run_duration_seconds:
            raise RunTimeoutError(
                f"Execution duration {elapsed:.2f}s exceeded max {self._settings.max_run_duration_seconds}s"
            )
        if ctx.step_count >= self._settings.max_agent_steps:
            raise BudgetExhaustedError(
                f"Agent step count {ctx.step_count} reached max {self._settings.max_agent_steps}"
            )

    def _transition(
        self,
        ctx: RunContext,
        to_state: RunState,
        rationale: str,
        *,
        error_message: str | None = None,
        final_summary: str | None = None,
    ) -> None:
        from_state = ctx.run.state
        ctx.run = self._repo.transition_state(
            ctx.run.run_id,
            to_state,
            rationale,
            error_message=error_message,
            final_summary=final_summary,
        )
        ctx.step_count += 1
        self._repo.update_counters(
            ctx.run.run_id,
            step_count=ctx.step_count,
            patch_retries=ctx.patch_retries,
            model_calls=ctx.model_calls,
            model_tokens=ctx.model_tokens,
        )
        self._tracer.record(
            ctx.run.run_id,
            "STATE_TRANSITION",
            {
                "from_state": from_state.value,
                "to_state": to_state.value,
                "rationale": rationale,
                "step_count": ctx.step_count,
            },
        )

    def _terminate(self, ctx: RunContext, terminal_state: RunState, rationale: str, *, error: str) -> None:
        safe_error = redact_secrets(error, self._settings.configured_secrets())
        if ctx.run.state not in TERMINAL_STATES:
            self._transition(ctx, terminal_state, rationale, error_message=safe_error)
        self._repo.append_audit_event(
            run_id=ctx.run.run_id,
            actor="orchestrator",
            state=ctx.run.state,
            action="TERMINATE",
            rationale=rationale,
            error=safe_error,
        )

    def _plan_next_step(self, ctx: RunContext) -> tuple[RunState, str]:
        """Observe current context and plan the next state transition."""
        state = ctx.run.state
        if state == RunState.RECEIVED:
            return RunState.VALIDATING, "Validate repository allowlist and policy preconditions"
        if state == RunState.VALIDATING:
            return RunState.GATHERING_CONTEXT, "Repository validated; gather PR diff and CI logs"
        if state == RunState.GATHERING_CONTEXT:
            return RunState.PLANNING, "Context gathered; plan test reproduction and analysis"
        if state == RunState.PLANNING:
            if self._is_docs_only_pr(ctx):
                return RunState.ANALYZING, "Docs-only change detected; analyze documentation request without code test sandbox"
            return RunState.EXECUTING_TESTS, "Execute baseline tests in isolated sandbox"
        if state == RunState.EXECUTING_TESTS:
            return RunState.DECIDING, "Evaluate baseline test results"
        if state == RunState.ANALYZING:
            return RunState.DECIDING, "Evaluate root-cause analysis"
        if state == RunState.DECIDING:
            if ctx.verification_tests is not None and ctx.verification_tests.exit_code == 0:
                return RunState.REPORTING, "Verified patch passes tests; proceed to reporting"
            if ctx.baseline_tests is not None and ctx.baseline_tests.exit_code == 0:
                return RunState.REPORTING, "Baseline tests pass; no patch needed"
            if self._is_docs_only_pr(ctx) and ctx.diagnosis is not None:
                if ctx.proposed_patch is not None or not ctx.diagnosis.needs_patch:
                    return RunState.REPORTING, "Docs-only analysis/patch validated; proceed to reporting"
                return RunState.PATCHING, "Docs-only change requires minimal documentation patch"
            if ctx.diagnosis is None:
                return RunState.ANALYZING, "Baseline tests failed; analyze root cause"
            if ctx.diagnosis.needs_patch and ctx.patch_retries <= self._settings.max_patch_retries:
                return RunState.PATCHING, "Root cause identified; generate minimal patch"
            return RunState.ESCALATED, "Patch retries exhausted or automated fix not viable"
        if state == RunState.PATCHING:
            if self._is_docs_only_pr(ctx):
                return RunState.DECIDING, "Docs-only patch validated by policy; skip code test sandbox"
            return RunState.VERIFYING, "Verify generated patch in isolated sandbox"
        if state == RunState.VERIFYING:
            if ctx.verification_tests is not None and ctx.verification_tests.exit_code == 0:
                return RunState.DECIDING, "Patch verification succeeded"
            if ctx.patch_retries < self._settings.max_patch_retries:
                ctx.patch_retries += 1
                return RunState.PATCHING, f"Patch verification failed; retry {ctx.patch_retries}"
            return RunState.ESCALATED, "Patch verification failed and retry budget exhausted"
        if state == RunState.REPORTING:
            return RunState.COMPLETED, "Reporting finished"
        raise RuntimeError(f"No transition planned from state {state.value}")

    def _execute_state(self, ctx: RunContext, token: CancellationToken) -> None:
        state = ctx.run.state

        if state == RunState.VALIDATING:
            decision = self._policy.validate_repo(ctx.run.repo)
            self._repo.append_audit_event(
                run_id=ctx.run.run_id,
                actor="policy_engine",
                state=state,
                action="VALIDATE_REPO",
                rationale="Check repository allowlist before fetching external data",
                sanitized_params={"repo": ctx.run.repo},
                policy_decision="ALLOW" if decision.allowed else "DENY",
                policy_reason=f"{decision.rule_id}: {decision.reason}",
            )
            if not decision.allowed:
                raise PolicyViolationError(f"{decision.rule_id}: {decision.reason}")
            return

        if state == RunState.GATHERING_CONTEXT:
            ctx.pr_context = self._invoke_with_retry(
                ctx,
                token,
                tool_name="fetch_pr_context",
                params={
                    "repo": ctx.run.repo,
                    "pr_number": ctx.run.pr_number,
                    "head_sha": ctx.run.head_sha,
                },
                rationale="Fetch PR metadata and diff",
            )
            ctx.ci_logs = self._invoke_with_retry(
                ctx,
                token,
                tool_name="fetch_ci_logs",
                params={"repo": ctx.run.repo, "head_sha": ctx.run.head_sha},
                rationale="Fetch failed CI check logs",
            )
            return

        if state == RunState.EXECUTING_TESTS:
            ctx.baseline_tests = self._invoke_with_retry(
                ctx,
                token,
                tool_name="run_sandbox_tests",
                params={
                    "repo": ctx.run.repo,
                    "head_sha": ctx.run.head_sha,
                    "test_command": ["pytest", "-q"],
                },
                rationale="Reproduce PR test behavior in isolated sandbox",
            )
            return

        if state == RunState.ANALYZING:
            self._check_model_budget(ctx)
            diff_wrapped = wrap_untrusted_content(
                "pr_diff",
                ctx.pr_context.diff_untrusted if ctx.pr_context else "",
                self._settings.max_diff_bytes,
            )
            logs_wrapped = wrap_untrusted_content(
                "ci_logs",
                ctx.ci_logs.logs_untrusted if ctx.ci_logs else "",
                self._settings.max_log_bytes,
            )
            test_out = ""
            if ctx.baseline_tests:
                test_out = wrap_untrusted_content(
                    "sandbox_stdout_stderr",
                    f"{ctx.baseline_tests.stdout}\n{ctx.baseline_tests.stderr}",
                    self._settings.max_log_bytes,
                )
            result: AnalyzeFailureOutput = self._invoke_with_retry(
                ctx,
                token,
                tool_name="analyze_failure",
                params={
                    "repo": ctx.run.repo,
                    "pr_number": ctx.run.pr_number,
                    "diff_untrusted": diff_wrapped,
                    "logs_untrusted": logs_wrapped,
                    "test_output_untrusted": test_out,
                },
                rationale="Diagnose root cause from untrusted PR diff and test logs",
            )
            ctx.diagnosis = result
            self._record_model_usage(ctx, result.tokens_used)
            return

        if state == RunState.PATCHING:
            self._check_model_budget(ctx)
            file_context_text = self._gather_source_context_for_patch(ctx)
            combined_diff = (
                (ctx.pr_context.diff_untrusted if ctx.pr_context else "")
                + ("\n\n" + file_context_text if file_context_text else "")
            )
            patch_out: ProposePatchOutput = self._invoke_with_retry(
                ctx,
                token,
                tool_name="propose_patch",
                params={
                    "repo": ctx.run.repo,
                    "root_cause_summary": ctx.diagnosis.root_cause_summary if ctx.diagnosis else "",
                    "suspected_files": ctx.diagnosis.suspected_files if ctx.diagnosis else [],
                    "diff_untrusted": combined_diff,
                    "test_output_untrusted": (
                        f"{ctx.baseline_tests.stdout}\n{ctx.baseline_tests.stderr}"
                        if ctx.baseline_tests
                        else ""
                    ),
                },
                rationale="Generate minimal candidate patch",
            )
            patch_decision = self._policy.validate_patch(patch_out.patch_diff)
            self._repo.append_audit_event(
                run_id=ctx.run.run_id,
                actor="policy_engine",
                state=state,
                action="VALIDATE_PATCH",
                rationale="Validate candidate patch before sandbox verification",
                policy_decision="ALLOW" if patch_decision.allowed else "DENY",
                policy_reason=f"{patch_decision.rule_id}: {patch_decision.reason}",
            )
            if not patch_decision.allowed:
                raise PolicyViolationError(f"{patch_decision.rule_id}: {patch_decision.reason}")
            ctx.proposed_patch = patch_out
            self._record_model_usage(ctx, patch_out.tokens_used)
            return

        if state == RunState.VERIFYING:
            ctx.verification_tests = self._invoke_with_retry(
                ctx,
                token,
                tool_name="run_sandbox_tests",
                params={
                    "repo": ctx.run.repo,
                    "head_sha": ctx.run.head_sha,
                    "test_command": ["pytest", "-q"],
                    "patch_diff": ctx.proposed_patch.patch_diff if ctx.proposed_patch else None,
                },
                rationale="Verify candidate patch passes tests in isolated sandbox",
            )
            if ctx.verification_tests.exit_code != 0:
                self._repo.append_audit_event(
                    run_id=ctx.run.run_id,
                    actor="orchestrator",
                    state=state,
                    action="PATCH_VERIFICATION_FAILED",
                    rationale=f"Candidate patch attempt {ctx.patch_retries + 1} failed verification; discarding candidate",
                    sanitized_result={
                        "exit_code": ctx.verification_tests.exit_code,
                        "patch_retries": ctx.patch_retries,
                    },
                    error=f"Verification exited with {ctx.verification_tests.exit_code}",
                    retry_count=ctx.patch_retries,
                )
            return

        if state == RunState.REPORTING:
            if (
                self._remediation is not None
                and self._workspace_resolver is not None
                and ctx.baseline_tests is not None
                and ctx.baseline_tests.exit_code != 0
                and ctx.verification_tests is not None
                and ctx.verification_tests.exit_code == 0
                and ctx.proposed_patch is not None
                and self._settings.is_live_mode()
                and getattr(ctx.run, "execution_origin", "") in {"live_manual", "live_webhook"}
                and not str(ctx.run.input_ref or "").startswith("dev_replay_simulated:")
                and self._policy.validate_remediation_allowed(ctx.run.repo).allowed
            ):
                updated_files = self._compute_updated_files(
                    self._workspace_resolver(ctx.run.repo, ctx.run.head_sha),
                    ctx.proposed_patch.patch_diff,
                )
                baseline_sr = SandboxResult(
                    exit_code=ctx.baseline_tests.exit_code,
                    stdout=ctx.baseline_tests.stdout,
                    stderr=ctx.baseline_tests.stderr,
                    duration_ms=ctx.baseline_tests.duration_ms,
                    timed_out=ctx.baseline_tests.timed_out,
                    container_id="baseline",
                )
                verify_sr = SandboxResult(
                    exit_code=ctx.verification_tests.exit_code,
                    stdout=ctx.verification_tests.stdout,
                    stderr=ctx.verification_tests.stderr,
                    duration_ms=ctx.verification_tests.duration_ms,
                    timed_out=ctx.verification_tests.timed_out,
                    container_id="verify",
                )
                ctx.remediation_outcome = self._remediation.publish_remediation(
                    run_id=ctx.run.run_id,
                    repo=ctx.run.repo,
                    pr_number=ctx.run.pr_number,
                    expected_head_sha=ctx.run.head_sha,
                    base_branch=ctx.run.head_branch,
                    baseline=baseline_sr,
                    verification=verify_sr,
                    regression=verify_sr,
                    patch_diff=ctx.proposed_patch.patch_diff,
                    updated_files=updated_files,
                    cancellation_token=token,
                    execution_origin=ctx.run.execution_origin,
                )
                self._repo.append_audit_event(
                    run_id=ctx.run.run_id,
                    actor="remediation_engine",
                    state=state,
                    action="PUBLISH_DRAFT_REMEDIATION_PR",
                    rationale=ctx.remediation_outcome.reason,
                    policy_decision="ALLOW",
                    policy_reason="REMEDIATION_ALLOWED",
                    sanitized_result={
                        "branch_name": ctx.remediation_outcome.branch_name,
                        "commit_sha": ctx.remediation_outcome.commit_sha,
                        "pr_number": ctx.remediation_outcome.pr_number,
                        "pr_url": ctx.remediation_outcome.pr_url,
                    },
                )
                self._tracer.record(
                    ctx.run.run_id,
                    "REMEDIATION_PUBLISHED",
                    {
                        "branch_name": ctx.remediation_outcome.branch_name,
                        "commit_sha": ctx.remediation_outcome.commit_sha,
                        "pr_number": ctx.remediation_outcome.pr_number,
                        "pr_url": ctx.remediation_outcome.pr_url,
                    },
                )

            summary = self._build_report_summary(ctx)
            if (
                self._settings.allow_github_write_actions
                and self._settings.is_live_mode()
                and getattr(ctx.run, "execution_origin", "") in {"live_manual", "live_webhook"}
                and not str(ctx.run.input_ref or "").startswith("dev_replay_simulated:")
            ):
                already_commented = self._has_existing_comment_for_sha(ctx)
                if already_commented:
                    self._repo.append_audit_event(
                        run_id=ctx.run.run_id,
                        actor="orchestrator",
                        state=state,
                        action="SKIP_DUPLICATE_COMMENT",
                        rationale=f"Agent comment already exists for SHA {ctx.run.head_sha[:7]}",
                        policy_decision="ALLOW",
                        policy_reason="DUPLICATE_COMMENT_PREVENTED",
                    )
                else:
                    from pr_guardian.github.client import reset_execution_origin, set_execution_origin

                    origin_token = set_execution_origin(ctx.run.execution_origin)
                    try:
                        ctx.report_result = self._invoke_with_retry(
                            ctx,
                            token,
                            tool_name="post_pr_comment",
                            params={
                                "repo": ctx.run.repo,
                                "pr_number": ctx.run.pr_number,
                                "target_branch": ctx.run.head_branch,
                                "body": summary,
                            },
                            rationale="Post evidence-backed report to allowlisted PR",
                        )
                    finally:
                        reset_execution_origin(origin_token)
            else:
                self._repo.append_audit_event(
                    run_id=ctx.run.run_id,
                    actor="policy_engine",
                    state=state,
                    action="SKIP_EXTERNAL_WRITE",
                    rationale="ALLOW_GITHUB_WRITE_ACTIONS is false; stored report locally only",
                    policy_decision="DENY",
                    policy_reason="GITHUB_WRITE_DISABLED",
                )
            self._repo.transition_state(
                ctx.run.run_id,
                RunState.COMPLETED,
                "Run completed with evidence summary",
                final_summary=summary,
            )
            ctx.run = self._repo.get_run(ctx.run.run_id)  # type: ignore[assignment]
            return

    def _invoke_with_retry(
        self,
        ctx: RunContext,
        token: CancellationToken,
        *,
        tool_name: str,
        params: dict[str, Any],
        rationale: str,
    ) -> Any:
        attempt = 0
        while True:
            self._check_guards(ctx, token)
            try:
                res = self._tools.execute(
                    state=ctx.run.state,
                    tool_name=tool_name,
                    raw_params=params,
                )
                self._repo.append_audit_event(
                    run_id=ctx.run.run_id,
                    actor="orchestrator",
                    state=ctx.run.state,
                    action="TOOL_CALL",
                    rationale=rationale,
                    tool_name=tool_name,
                    sanitized_params=res.sanitized_params,
                    policy_decision="ALLOW",
                    policy_reason=f"{res.policy_decision.rule_id}: {res.policy_decision.reason}",
                    sanitized_result=res.sanitized_output,
                    retry_count=attempt,
                )
                self._tracer.record(
                    ctx.run.run_id,
                    "TOOL_CALL",
                    {
                        "state": ctx.run.state.value,
                        "tool_name": tool_name,
                        "rationale": rationale,
                        "params": res.sanitized_params,
                        "policy_decision": "ALLOW",
                        "result": res.sanitized_output,
                        "retry_count": attempt,
                    },
                )
                return res.output
            except TransientToolError as exc:
                safe_err = redact_secrets(str(exc), self._settings.configured_secrets())
                can_retry = self._step_retry_policy.can_retry(attempt)
                self._repo.append_audit_event(
                    run_id=ctx.run.run_id,
                    actor="orchestrator",
                    state=ctx.run.state,
                    action="TOOL_RETRY" if can_retry else "TOOL_FAILED",
                    rationale=rationale,
                    tool_name=tool_name,
                    error=safe_err,
                    retry_count=attempt,
                )
                self._tracer.record(
                    ctx.run.run_id,
                    "TOOL_ERROR",
                    {
                        "state": ctx.run.state.value,
                        "tool_name": tool_name,
                        "error": safe_err,
                        "retry_count": attempt,
                        "will_retry": can_retry,
                    },
                )
                if not can_retry:
                    raise BudgetExhaustedError(
                        f"Tool '{tool_name}' failed after {attempt + 1} attempts: {safe_err}"
                    ) from exc
                attempt += 1

    def _check_model_budget(self, ctx: RunContext) -> None:
        if ctx.model_calls >= self._settings.max_model_calls:
            raise BudgetExhaustedError(
                f"Model calls {ctx.model_calls} reached limit {self._settings.max_model_calls}"
            )
        if ctx.model_tokens >= self._settings.max_model_tokens:
            raise BudgetExhaustedError(
                f"Model tokens {ctx.model_tokens} reached limit {self._settings.max_model_tokens}"
            )

    def _record_model_usage(self, ctx: RunContext, tokens_used: int) -> None:
        ctx.model_calls += 1
        ctx.model_tokens += max(0, tokens_used)
        self._repo.update_counters(
            ctx.run.run_id,
            model_calls=ctx.model_calls,
            model_tokens=ctx.model_tokens,
        )

    def _has_existing_comment_for_sha(self, ctx: RunContext) -> bool:
        if not self._tools.is_registered("fetch_agent_comments"):
            return False
        sha_marker = f"<!-- pr-guardian-sha:{ctx.run.head_sha} -->"
        try:
            res = self._tools.execute(
                state=RunState.GATHERING_CONTEXT,
                tool_name="fetch_agent_comments",
                raw_params={"repo": ctx.run.repo, "pr_number": ctx.run.pr_number},
            )
            comments = getattr(res.output, "comments", []) or []
            return any(sha_marker in str(c.get("body") or "") for c in comments)
        except Exception:
            return False

    @staticmethod
    def _is_docs_only_pr(ctx: RunContext) -> bool:
        """Return True when all changed files are safe Markdown docs and no code CI failed."""
        if not ctx.pr_context or not ctx.pr_context.changed_files:
            return False
        if ctx.ci_logs and ctx.ci_logs.failed_checks:
            return False
        for path in ctx.pr_context.changed_files:
            norm = path.replace("\\", "/").lower()
            if not norm.endswith(".md") or norm.startswith(".github/") or ".." in norm:
                return False
        return True

    def _gather_source_context_for_patch(self, ctx: RunContext) -> str:
        if self._workspace_resolver is None:
            return ""
        try:
            ws_dir = self._workspace_resolver(ctx.run.repo, ctx.run.head_sha)
        except Exception:
            return ""
        candidates = list(ctx.diagnosis.suspected_files if ctx.diagnosis else [])
        if ctx.pr_context:
            for f in ctx.pr_context.changed_files:
                if f not in candidates:
                    candidates.append(f)
        chunks: list[str] = []
        for rel in candidates[:5]:
            p = (ws_dir / rel).resolve()
            if p.is_file() and str(p).startswith(str(ws_dir.resolve())):
                content = p.read_text(encoding="utf-8", errors="replace")
                chunks.append(f"=== FILE: {rel} ===\n{content}")
        return "\n\n".join(chunks)

    @staticmethod
    def _compute_updated_files(repo_dir: Path, patch_diff: str) -> dict[str, str]:
        with tempfile.TemporaryDirectory(prefix="prg_pub_") as tmp_dir:
            staged = Path(tmp_dir) / "ws"
            shutil.copytree(repo_dir, staged, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))
            DockerSandbox._apply_patch_to_staged_dir(staged, patch_diff)
            updated: dict[str, str] = {}
            for line in patch_diff.splitlines():
                if line.startswith("+++ "):
                    rel = line[4:].strip().split("\t")[0]
                    if rel == "/dev/null":
                        continue
                    if rel.startswith("b/"):
                        rel = rel[2:]
                    target = (staged / rel).resolve()
                    if target.is_file() and str(target).startswith(str(staged.resolve())):
                        updated[rel] = target.read_text(encoding="utf-8", errors="replace")
            return updated

    @staticmethod
    def _build_report_summary(ctx: RunContext) -> str:
        if ctx.remediation_outcome and ctx.remediation_outcome.published:
            return (
                f"Verified fix for {ctx.run.repo}#{ctx.run.pr_number} "
                f"(baseline exit={ctx.baseline_tests.exit_code if ctx.baseline_tests else 'n/a'}, "
                f"verified exit=0). Draft PR: {ctx.remediation_outcome.pr_url}"
            )
        if ctx.verification_tests and ctx.verification_tests.exit_code == 0:
            return (
                f"Verified fix for {ctx.run.repo}#{ctx.run.pr_number} "
                f"(baseline exit={ctx.baseline_tests.exit_code if ctx.baseline_tests else 'n/a'}, "
                f"verified exit=0)."
            )
        if ctx.baseline_tests and ctx.baseline_tests.exit_code == 0:
            return f"Baseline tests passed for {ctx.run.repo}#{ctx.run.pr_number} (exit=0)."
        if Orchestrator._is_docs_only_pr(ctx):
            return f"Docs-only maintenance check completed for {ctx.run.repo}#{ctx.run.pr_number}."
        return f"Analysis completed for {ctx.run.repo}#{ctx.run.pr_number}."
