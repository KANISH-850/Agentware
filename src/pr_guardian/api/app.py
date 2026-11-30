"""FastAPI application factory, lifecycle recovery, and HTTP/SSE routes."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
import hmac
import httpx
from sse_starlette.sse import EventSourceResponse

from pr_guardian.agent.ai_tools import register_intelligence_and_sandbox_tools
from pr_guardian.agent.cancellation import CancellationController
from pr_guardian.agent.errors import DuplicateJobError
from pr_guardian.agent.gemini_reasoner import GeminiReasoner
from pr_guardian.agent.orchestrator import Orchestrator, get_current_cancellation_token
from pr_guardian.agent.remediation import EvidenceGatedRemediationEngine
from pr_guardian.agent.states import RunState, TERMINAL_STATES
from pr_guardian.agent.tools import ToolRegistry
from pr_guardian.agent.tracing import TraceLogger
from pr_guardian.agent.worker import BackgroundWorker
from pr_guardian.api.schemas import (
    CreateRunRequest,
    KillSwitchRequest,
    KillSwitchResponse,
    ProofOfFixReceipt,
    RunDetailResponse,
    RunResponse,
)
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.github.tools import register_github_tools
from pr_guardian.github.webhook import parse_github_event, verify_webhook_signature
from pr_guardian.github.workspace import GitHubWorkspaceStager
from pr_guardian.safety.policy import DESTRUCTIVE_OPERATIONS, PolicyEngine
from pr_guardian.sandbox.runner import DockerSandbox
from pr_guardian.storage.database import Database, RunRecord, RunRepository
from pr_guardian.storage.queue import JobQueue


@dataclass
class AppContainer:
    """Dependency container attached to `app.state.container`."""

    settings: Settings
    db: Database
    repo: RunRepository
    queue: JobQueue
    policy: PolicyEngine
    cancellation: CancellationController
    tracer: TraceLogger
    tools: ToolRegistry
    orchestrator: Orchestrator
    github_client: GitHubClient
    worker: BackgroundWorker


def build_container(
    settings: Settings | None = None,
    tools: ToolRegistry | None = None,
    github_transport: httpx.BaseTransport | None = None,
) -> AppContainer:
    cfg = settings or Settings()
    db = Database(cfg.database_path)
    repo = RunRepository(db)
    queue = JobQueue(db)
    policy = PolicyEngine(cfg)
    persisted_ks = repo.get_system_setting("kill_switch") == "true"
    effective_ks = cfg.kill_switch or persisted_ks
    cfg.kill_switch = effective_ks
    cancellation = CancellationController(initial_kill_switch=effective_ks)
    tracer = TraceLogger(cfg.traces_dir, secrets=cfg.configured_secrets())
    github_client = GitHubClient(cfg, transport=github_transport)
    workspace_stager = GitHubWorkspaceStager(cfg, github_client)
    remediation_engine = EvidenceGatedRemediationEngine(cfg, policy, github_client)
    registry = tools or ToolRegistry(cfg, policy)
    if tools is None:
        register_github_tools(registry, github_client, cfg)
        register_intelligence_and_sandbox_tools(
            registry,
            GeminiReasoner(cfg),
            DockerSandbox(cfg, policy),
            workspace_resolver=workspace_stager.resolve,
            token_lookup=lambda _r, _s: get_current_cancellation_token(),
        )
    orchestrator = Orchestrator(
        settings=cfg,
        repo=repo,
        queue=queue,
        policy=policy,
        tools=registry,
        tracer=tracer,
        cancellation=cancellation,
        remediation=remediation_engine,
        workspace_resolver=workspace_stager.resolve,
    )
    worker = BackgroundWorker(
        queue=queue,
        orchestrator=orchestrator,
        poll_interval_seconds=cfg.worker_poll_interval_seconds,
    )
    return AppContainer(
        settings=cfg,
        db=db,
        repo=repo,
        queue=queue,
        policy=policy,
        cancellation=cancellation,
        tracer=tracer,
        tools=registry,
        orchestrator=orchestrator,
        github_client=github_client,
        worker=worker,
    )


def _to_run_response(run: RunRecord, job_id: str | None = None) -> RunResponse:
    return RunResponse(
        run_id=run.run_id,
        job_id=job_id,
        repo=run.repo,
        pr_number=run.pr_number,
        head_sha=run.head_sha,
        base_branch=run.base_branch,
        head_branch=run.head_branch,
        state=run.state.value,
        step_count=run.step_count,
        patch_retries=run.patch_retries,
        model_calls=run.model_calls,
        model_tokens=run.model_tokens,
        error_message=run.error_message,
        final_summary=run.final_summary,
        created_at=run.created_at,
        updated_at=run.updated_at,
        completed_at=run.completed_at,
    )


def create_app(
    settings: Settings | None = None,
    tools: ToolRegistry | None = None,
    github_transport: httpx.BaseTransport | None = None,
    enable_worker: bool = True,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or Settings()
    config_errors = cfg.validate_startup_configuration()
    if config_errors:
        raise ValueError(f"Startup configuration validation failed: {'; '.join(config_errors)}")

    container = build_container(
        settings=cfg,
        tools=tools,
        github_transport=github_transport,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.recovery_report = container.orchestrator.recover_on_startup()
        if enable_worker:
            container.worker.start()
        try:
            yield
        finally:
            if enable_worker:
                await container.worker.stop()
            container.github_client.close()

    app = FastAPI(
        title="PR Guardian",
        version="0.1.0",
        description="Autonomous AI PR analysis and sandboxed patch verification agent.",
        lifespan=lifespan,
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[container.settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    import time as _time
    from collections import defaultdict, deque

    _auth_failures: dict[str, deque[float]] = defaultdict(deque)
    _AUTH_RATE_WINDOW_SEC = 60.0
    _AUTH_MAX_FAILURES = 10
    _active_sse_count = 0
    _MAX_SSE_SUBSCRIPTIONS = 20
    _MAX_PENDING_JOBS = 100
    import threading as _threading
    _queue_admission_lock = _threading.Lock()

    def require_operator_auth(
        request: Request,
        x_operator_token: str | None = Header(default=None, alias="X-Operator-Token"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> None:
        client_ip = request.client.host if request.client else "unknown"
        now = _time.monotonic()
        failures = _auth_failures[client_ip]
        while failures and now - failures[0] > _AUTH_RATE_WINDOW_SEC:
            failures.popleft()
        if len(failures) >= _AUTH_MAX_FAILURES:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many invalid authentication attempts; please retry later",
            )

        provided = x_operator_token
        if not provided and authorization and authorization.lower().startswith("bearer "):
            provided = authorization[7:].strip()
        expected = container.settings.operator_api_token
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            failures.append(now)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Valid operator authentication token required",
            )

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "kill_switch": container.cancellation.kill_switch_active,
            "registered_tools": container.tools.list_tools(),
        }

    @app.get("/api/overview", dependencies=[Depends(require_operator_auth)])
    def get_overview() -> dict[str, Any]:
        counts = container.repo.get_overview_counts()
        return {
            "agent_available": not container.cancellation.kill_switch_active,
            "kill_switch_active": container.cancellation.kill_switch_active,
            "allowed_repos": container.settings.github_allowed_repos,
            "remediation_allowed_repos": container.settings.remediation_allowed_repos,
            **counts,
        }

    @app.get("/api/safety", dependencies=[Depends(require_operator_auth)])
    def get_safety_status() -> dict[str, Any]:
        return {
            "kill_switch_active": container.cancellation.kill_switch_active,
            "allow_github_write_actions": container.settings.allow_github_write_actions,
            "allow_autonomous_remediation": container.settings.allow_autonomous_remediation,
            "sandbox_network_disabled": container.settings.sandbox_network_disabled,
            "allowed_repos": container.settings.github_allowed_repos,
            "remediation_allowed_repos": container.settings.remediation_allowed_repos,
            "protected_branches": container.settings.protected_branches,
            "blocked_operations": sorted(DESTRUCTIVE_OPERATIONS),
            "budgets": {
                "max_agent_steps": container.settings.max_agent_steps,
                "max_patch_retries": container.settings.max_patch_retries,
                "max_run_duration_seconds": container.settings.max_run_duration_seconds,
                "max_model_calls": container.settings.max_model_calls,
                "max_model_tokens": container.settings.max_model_tokens,
                "max_patch_files": container.settings.max_patch_files,
                "max_patch_lines": container.settings.max_patch_lines,
            },
        }

    @app.post(
        "/api/runs",
        response_model=RunResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(require_operator_auth)],
    )
    def create_run(req: CreateRunRequest, background_tasks: BackgroundTasks) -> RunResponse:
        if container.cancellation.kill_switch_active:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Global kill switch is active",
            )
        # SECTION 6: Explicit authorization before scheduling or creating a runnable job
        repo_dec = container.policy.validate_repo(req.repo)
        if not repo_dec.allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"{repo_dec.rule_id}: {repo_dec.reason}",
            )
        counts = container.repo.get_overview_counts()
        with _queue_admission_lock:
            counts = container.repo.get_overview_counts()
            if counts.get("active_runs", 0) >= _MAX_PENDING_JOBS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Job queue capacity reached; try again later",
                )
            origin = "demo_simulated" if container.settings.is_demo_mode() else "live_manual"
            run = container.repo.create_run(
                repo=req.repo,
                pr_number=req.pr_number,
                head_sha=req.head_sha,
                base_branch=req.base_branch,
                head_branch=req.head_branch,
                input_ref=req.input_ref,
                execution_origin=origin,
            )
        try:
            job = container.queue.enqueue(
                run_id=run.run_id,
                repo=req.repo,
                pr_number=req.pr_number,
                head_sha=req.head_sha,
            )
        except DuplicateJobError as exc:
            container.repo.transition_state(
                run.run_id,
                container.repo.get_run(run.run_id).state.__class__("CANCELLED"),  # type: ignore[union-attr]
                "Duplicate active job prevented",
                error_message=str(exc),
            )
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        if req.execute_async:
            background_tasks.add_task(container.orchestrator.execute_run, run.run_id, job.job_id)

        return _to_run_response(run, job_id=job.job_id)

    @app.get("/api/runs", response_model=list[RunResponse], dependencies=[Depends(require_operator_auth)])
    def list_runs(limit: int = 50) -> list[RunResponse]:
        bounded_limit = max(1, min(limit, 200))
        return [_to_run_response(r) for r in container.repo.list_runs(limit=bounded_limit)]

    @app.get("/api/runs/{run_id}", response_model=RunDetailResponse, dependencies=[Depends(require_operator_auth)])
    def get_run(run_id: str) -> RunDetailResponse:
        run = container.repo.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        base = _to_run_response(run)
        return RunDetailResponse(
            **base.model_dump(),
            transitions=container.repo.get_transitions(run_id),
            audit_events=container.repo.get_audit_events(run_id),
        )

    @app.get("/api/runs/{run_id}/receipt", response_model=ProofOfFixReceipt, dependencies=[Depends(require_operator_auth)])
    def get_run_receipt(run_id: str) -> ProofOfFixReceipt:
        run = container.repo.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        trace_events = container.tracer.read_trace(run_id)
        audit_events = container.repo.get_audit_events(run_id)

        failing_tests: list[str] = []
        root_cause = "Unavailable"
        changed_files: list[str] = []
        applied_patch: str | None = None
        before_exit: int | None = None
        after_exit: int | None = None
        rem_branch: str | None = None
        rem_pr_url: str | None = None
        rem_pr_num: int | None = None
        rem_commit: str | None = None

        for ev in trace_events:
            etype = ev.get("event_type")
            payload = ev.get("payload", {})
            if etype == "TOOL_CALL":
                tname = payload.get("tool_name")
                res = payload.get("result", {})
                if tname == "run_sandbox_tests":
                    if before_exit is None:
                        before_exit = res.get("exit_code")
                        stdout = res.get("stdout", "")
                        for line in stdout.splitlines():
                            if line.startswith("FAILED "):
                                failing_tests.append(line.split()[1] if len(line.split()) > 1 else line)
                    else:
                        after_exit = res.get("exit_code")
                elif tname == "propose_patch":
                    applied_patch = res.get("patch_diff")
                    root_cause = res.get("rationale", root_cause)
                elif tname == "fetch_pr_context":
                    changed_files = res.get("changed_files", [])
            elif etype == "REMEDIATION_PUBLISHED":
                rem_branch = payload.get("branch_name")
                rem_pr_url = payload.get("pr_url")
                rem_pr_num = payload.get("pr_number")
                rem_commit = payload.get("commit_sha")

        policy_decisions = [
            {"action": a.get("action"), "decision": a.get("policy_decision"), "reason": a.get("policy_reason")}
            for a in audit_events if a.get("policy_decision")
        ]

        # Estimated cost for gemini-3.1-flash-lite / flash: ~$0.075 per 1M tokens
        est_cost = round((run.model_tokens / 1_000_000.0) * 0.075, 5)

        duration = None
        if run.completed_at and run.created_at:
            try:
                from datetime import datetime
                t0 = datetime.fromisoformat(run.created_at)
                t1 = datetime.fromisoformat(run.completed_at)
                duration = round((t1 - t0).total_seconds(), 2)
            except Exception:
                pass

        return ProofOfFixReceipt(
            run_id=run.run_id,
            repo=run.repo,
            original_pr_number=run.pr_number,
            original_pr_url=f"https://github.com/{run.repo}/pull/{run.pr_number}",
            head_sha=run.head_sha,
            observed_failing_tests=failing_tests,
            root_cause_summary=root_cause,
            changed_files=changed_files,
            applied_patch=applied_patch,
            policy_decisions=policy_decisions,
            before_test_exit_code=before_exit,
            after_test_exit_code=after_exit,
            model_calls=run.model_calls,
            model_tokens=run.model_tokens,
            estimated_cost_usd=est_cost,
            remediation_branch=rem_branch,
            remediation_pr_url=rem_pr_url,
            remediation_pr_number=rem_pr_num,
            remediation_commit_sha=rem_commit,
            terminal_state=run.state.value if hasattr(run.state, "value") else str(run.state),
            duration_seconds=duration,
        )

    @app.get("/api/runs/{run_id}/trace", dependencies=[Depends(require_operator_auth)])
    def get_run_trace(run_id: str) -> dict[str, Any]:
        run = container.repo.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        return {"run_id": run_id, "events": container.tracer.read_trace(run_id)}

    @app.get("/api/runs/{run_id}/trace/export", dependencies=[Depends(require_operator_auth)])
    def export_run_trace(run_id: str) -> PlainTextResponse:
        run = container.repo.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        path = container.tracer.trace_path(run_id)
        content = path.read_text(encoding="utf-8") if path.exists() else ""
        return PlainTextResponse(
            content=content,
            media_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.jsonl"'},
        )

    @app.get("/api/runs/{run_id}/events", dependencies=[Depends(require_operator_auth)])
    async def stream_run_events(run_id: str) -> EventSourceResponse:
        nonlocal _active_sse_count
        run = container.repo.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")

        if _active_sse_count >= _MAX_SSE_SUBSCRIPTIONS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Maximum active SSE subscriptions reached",
            )

        _active_sse_count += 1
        queue = container.tracer.subscribe(run_id)

        async def event_generator() -> AsyncIterator[dict[str, str]]:
            nonlocal _active_sse_count
            try:
                for idx, existing in enumerate(container.tracer.read_trace(run_id)):
                    yield {
                        "id": str(existing.get("event_id") or f"{existing.get('timestamp', '')}-{idx}"),
                        "event": existing["event_type"],
                        "data": json.dumps(existing),
                    }
                while True:
                    current = container.repo.get_run(run_id)
                    if current and current.state in TERMINAL_STATES and queue.empty():
                        break
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=1.0)
                        yield {
                            "id": str(item.get("event_id") or item.get("timestamp", "")),
                            "event": item["event_type"],
                            "data": json.dumps(item),
                        }
                    except asyncio.TimeoutError:
                        continue
            finally:
                container.tracer.unsubscribe(run_id, queue)
                _active_sse_count = max(0, _active_sse_count - 1)

        return EventSourceResponse(event_generator())

    @app.post("/api/runs/{run_id}/cancel", dependencies=[Depends(require_operator_auth)])
    def cancel_run(run_id: str) -> dict[str, Any]:
        run = container.repo.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        signalled = container.cancellation.cancel_run(run_id, "Cancelled by operator via API")
        cancelled_queued = container.queue.cancel_job_for_run(run_id)
        if cancelled_queued and run.state == RunState.RECEIVED:
            container.repo.transition_state(
                run_id,
                RunState.CANCELLED,
                "Queued run cancelled by operator",
                error_message="Cancelled while queued",
            )
            container.repo.append_audit_event(
                run_id=run_id,
                actor="operator",
                state=RunState.CANCELLED,
                action="CANCEL_QUEUED_RUN",
                rationale="Operator cancelled queued run",
            )
        updated = container.repo.get_run(run_id)
        return {
            "run_id": run_id,
            "signalled": signalled,
            "cancelled_queued": cancelled_queued,
            "state": updated.state.value if updated else run.state.value,
        }

    @app.get("/api/kill-switch", response_model=KillSwitchResponse, dependencies=[Depends(require_operator_auth)])
    def get_kill_switch() -> KillSwitchResponse:
        return KillSwitchResponse(active=container.cancellation.kill_switch_active)

    def _enqueue_webhook_event(
        *,
        event_type: str,
        delivery_id: str,
        payload: dict[str, Any],
        input_ref: str,
        simulated: bool,
    ) -> dict[str, Any]:
        if container.cancellation.kill_switch_active:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Global kill switch is active",
            )

        parsed = parse_github_event(
            event_type=event_type,
            payload=payload,
            bot_login=container.settings.github_bot_login,
        )
        if parsed is None:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={"status": "ignored", "reason": "Unsupported event/action or bot loop"},
            )

        repo_decision = container.policy.validate_repo(parsed.repo)
        if not repo_decision.allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"{repo_decision.rule_id}: {repo_decision.reason}",
            )

        if parsed.is_fork and not container.settings.github_allow_fork_prs:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted fork PRs are disabled by policy (GITHUB_ALLOW_FORK_PRS=false)",
            )

        with _queue_admission_lock:
            counts = container.repo.get_overview_counts()
            if counts.get("active_runs", 0) >= _MAX_PENDING_JOBS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Job queue capacity reached; try again later",
                )

            if not container.queue.record_delivery(delivery_id, event_type, parsed.repo):
                return JSONResponse(
                    status_code=status.HTTP_200_OK,
                    content={"status": "duplicate_ignored", "delivery_id": delivery_id},
                )

            to_cancel = container.queue.supersede_stale_jobs(
                repo=parsed.repo,
                pr_number=parsed.pr_number,
                new_head_sha=parsed.head_sha,
            )
            for stale_run_id in to_cancel:
                container.cancellation.cancel_run(stale_run_id, "Superseded by newer PR head SHA")

            origin = "dev_replay" if simulated else ("demo_simulated" if container.settings.is_demo_mode() else "live_webhook")
            run = container.repo.create_run(
                repo=parsed.repo,
                pr_number=parsed.pr_number,
                head_sha=parsed.head_sha,
                base_branch=parsed.base_branch,
                head_branch=parsed.head_branch,
                input_ref=input_ref,
                execution_origin=origin,
            )
        try:
            job = container.queue.enqueue(
                run_id=run.run_id,
                repo=parsed.repo,
                pr_number=parsed.pr_number,
                head_sha=parsed.head_sha,
            )
        except DuplicateJobError as exc:
            container.repo.transition_state(
                run.run_id,
                container.repo.get_run(run.run_id).state.__class__("CANCELLED"),  # type: ignore[union-attr]
                "Duplicate active job prevented",
                error_message=str(exc),
            )
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        container.tracer.record(
            run.run_id,
            "WEBHOOK_RECEIVED",
            {
                "delivery_id": delivery_id,
                "event_type": event_type,
                "action": parsed.action,
                "repo": parsed.repo,
                "pr_number": parsed.pr_number,
                "head_sha": parsed.head_sha,
                "is_fork": parsed.is_fork,
                "simulated_dev_replay": simulated,
            },
        )
        return {
            "status": "accepted",
            "run_id": run.run_id,
            "job_id": job.job_id,
            "delivery_id": delivery_id,
            "simulated_dev_replay": simulated,
        }

    @app.post("/webhooks/github", status_code=status.HTTP_202_ACCEPTED)
    async def github_webhook(
        request: Request,
        x_github_event: str = Header(..., alias="X-GitHub-Event"),
        x_github_delivery: str = Header(..., alias="X-GitHub-Delivery"),
        x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    ) -> dict[str, Any]:
        # SECTION 9: Bounded streaming request body size limit check (max_input_bytes)
        max_bytes = container.settings.max_input_bytes
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Webhook payload exceeds maximum size of {max_bytes} bytes",
                    )
            except ValueError:
                pass
        chunks: list[bytes] = []
        total_bytes = 0
        async for chunk in request.stream():
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Webhook payload exceeds maximum size of {max_bytes} bytes",
                )
            chunks.append(chunk)
        raw_body = b"".join(chunks)
        if not verify_webhook_signature(
            raw_body, x_hub_signature_256, container.settings.github_webhook_secret
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing GitHub webhook signature",
            )
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid JSON payload",
            )
        return _enqueue_webhook_event(
            event_type=x_github_event,
            delivery_id=x_github_delivery,
            payload=payload,
            input_ref=f"github_webhook:{x_github_delivery}",
            simulated=False,
        )

    @app.post(
        "/api/dev/replay-webhook",
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(require_operator_auth)],
    )
    async def dev_replay_webhook(
        request: Request,
        x_github_event: str = Header(default="pull_request", alias="X-GitHub-Event"),
        x_github_delivery: str = Header(default="dev-replay-delivery", alias="X-GitHub-Delivery"),
    ) -> dict[str, Any]:
        """Local development test event replay endpoint (explicitly labeled as simulated)."""
        if container.settings.is_live_mode():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Dev replay is completely disabled in live mode (BUILDSENTRY_MODE=live)",
            )
        if not container.settings.allow_dev_replay:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Dev replay disabled")
        payload = await request.json()
        return _enqueue_webhook_event(
            event_type=x_github_event,
            delivery_id=x_github_delivery,
            payload=payload,
            input_ref=f"dev_replay_simulated:{x_github_delivery}",
            simulated=True,
        )

    @app.post(
        "/api/kill-switch",
        response_model=KillSwitchResponse,
        dependencies=[Depends(require_operator_auth)],
    )
    def set_kill_switch(req: KillSwitchRequest) -> KillSwitchResponse:
        container.repo.set_system_setting("kill_switch", "true" if req.active else "false")
        container.cancellation.set_kill_switch(req.active)
        container.settings.kill_switch = req.active
        if req.active:
            queued_run_ids = container.queue.cancel_all_queued()
            for q_rid in queued_run_ids:
                q_run = container.repo.get_run(q_rid)
                if q_run and q_run.state not in TERMINAL_STATES:
                    container.repo.transition_state(
                        q_rid,
                        RunState.CANCELLED,
                        "Global emergency kill switch activated",
                        error_message="Cancelled by global kill switch while queued",
                    )
                    container.repo.append_audit_event(
                        run_id=q_rid,
                        actor="operator",
                        state=RunState.CANCELLED,
                        action="KILL_SWITCH_EVENT",
                        rationale="Global emergency stop cancelled queued run",
                    )
                    container.tracer.record(
                        q_rid,
                        "KILL_SWITCH_ACTIVATED",
                        {"action": "cancelled_queued_run"},
                    )
        return KillSwitchResponse(active=container.cancellation.kill_switch_active)

    return app
