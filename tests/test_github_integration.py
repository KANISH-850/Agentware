"""Phase 2 tests: GitHub webhook security, REST client reliability, typed tools, and dev replay."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from pr_guardian.agent.errors import PolicyViolationError, TransientToolError
from pr_guardian.agent.states import RunState
from pr_guardian.agent.tools import ToolRegistry
from pr_guardian.api.app import create_app
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.github.tools import register_github_tools
from pr_guardian.github.webhook import verify_webhook_signature
from pr_guardian.safety.policy import PolicyEngine


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _pr_payload(
    *,
    repo: str = "owner/test-repo",
    pr_number: int = 7,
    head_sha: str = "abc1234567",
    action: str = "opened",
    sender: str = "alice",
    head_repo: str | None = None,
) -> dict[str, Any]:
    return {
        "action": action,
        "sender": {"login": sender},
        "repository": {"full_name": repo},
        "pull_request": {
            "number": pr_number,
            "head": {
                "sha": head_sha,
                "ref": "fix/bug-7",
                "repo": {"full_name": head_repo or repo},
            },
            "base": {"ref": "main"},
        },
    }


def test_webhook_hmac_verification() -> None:
    body = b'{"hello":"world"}'
    secret = "super_webhook_secret"
    sig = _sign(body, secret)
    assert verify_webhook_signature(body, sig, secret)
    assert not verify_webhook_signature(body, "sha256=bad", secret)
    assert not verify_webhook_signature(body, None, secret)
    assert not verify_webhook_signature(body, sig, "")


def test_webhook_security_dedupe_forks_and_supersede(tmp_path: Path) -> None:
    secret = "webhook_test_secret"
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        GITHUB_WEBHOOK_SECRET=secret,
        GITHUB_ALLOW_FORK_PRS=False,
        DATABASE_PATH=tmp_path / "wh.db",
        TRACES_DIR=tmp_path / "traces",
    )
    app = create_app(settings=settings, enable_worker=False)

    with TestClient(app) as client:
        # 1. Invalid signature -> 401
        raw = json.dumps(_pr_payload()).encode("utf-8")
        r_bad = client.post(
            "/webhooks/github",
            content=raw,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-1",
                "X-Hub-Signature-256": "sha256=invalid",
            },
        )
        assert r_bad.status_code == 401

        # 2. Valid signature -> 202 accepted
        r_ok = client.post(
            "/webhooks/github",
            content=raw,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-1",
                "X-Hub-Signature-256": _sign(raw, secret),
            },
        )
        assert r_ok.status_code == 202
        run_id_1 = r_ok.json()["run_id"]
        job_id_1 = r_ok.json()["job_id"]

        # 3. Duplicate delivery ID -> ignored
        r_dup = client.post(
            "/webhooks/github",
            content=raw,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-1",
                "X-Hub-Signature-256": _sign(raw, secret),
            },
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["status"] == "duplicate_ignored"

        # 4. Synchronize with newer SHA supersedes old QUEUED job
        raw_sync = json.dumps(_pr_payload(action="synchronize", head_sha="def9876543")).encode("utf-8")
        r_sync = client.post(
            "/webhooks/github",
            content=raw_sync,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-2",
                "X-Hub-Signature-256": _sign(raw_sync, secret),
            },
        )
        assert r_sync.status_code == 202
        old_job = app.state.container.queue.get_job(job_id_1)
        assert old_job is not None and old_job.status == "SUPERSEDED"

        # 5. Non-allowlisted repo -> 403
        raw_evil = json.dumps(_pr_payload(repo="evil/other")).encode("utf-8")
        r_evil = client.post(
            "/webhooks/github",
            content=raw_evil,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-3",
                "X-Hub-Signature-256": _sign(raw_evil, secret),
            },
        )
        assert r_evil.status_code == 403

        # 6. Untrusted fork -> 403
        raw_fork = json.dumps(_pr_payload(head_repo="attacker/test-repo")).encode("utf-8")
        r_fork = client.post(
            "/webhooks/github",
            content=raw_fork,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-4",
                "X-Hub-Signature-256": _sign(raw_fork, secret),
            },
        )
        assert r_fork.status_code == 403

        # 7. Bot sender loop prevention -> ignored
        raw_bot = json.dumps(_pr_payload(sender="pr-guardian[bot]")).encode("utf-8")
        r_bot = client.post(
            "/webhooks/github",
            content=raw_bot,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-5",
                "X-Hub-Signature-256": _sign(raw_bot, secret),
            },
        )
        assert r_bot.status_code == 200
        assert r_bot.json()["status"] == "ignored"

        # 8. Trace persisted for webhook-created run
        op_hdr = {"X-Operator-Token": app.state.container.settings.operator_api_token}
        trace_resp = client.get(f"/api/runs/{run_id_1}/trace", headers=op_hdr)
        assert trace_resp.status_code == 200
        assert trace_resp.json()["events"][0]["event_type"] == "WEBHOOK_RECEIVED"


def test_github_client_tools_and_reliability(tmp_path: Path) -> None:
    """Tests typed GitHub tools and reliability using httpx.MockTransport (simulated HTTP)."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/owner/test-repo":
            return httpx.Response(200, json={"full_name": "owner/test-repo", "default_branch": "main", "private": True, "archived": False})
        if path == "/repos/owner/test-repo/pulls/7":
            return httpx.Response(
                200,
                json={
                    "number": 7,
                    "title": "Fix calc",
                    "body": "PR body",
                    "state": "open",
                    "changed_files": 1,
                    "head": {"sha": "abc1234567", "ref": "fix/7", "repo": {"full_name": "owner/test-repo"}},
                    "base": {"ref": "main"},
                },
            )
        if path == "/repos/owner/test-repo/pulls/7/files":
            return httpx.Response(200, json=[{"filename": "app.py", "patch": "@@ -1 +1 @@\n-1\n+2"}])
        if path == "/repos/owner/test-repo/contents/missing.py":
            return httpx.Response(404, json={"message": "Not Found"})
        if path == "/repos/owner/test-repo/commits/abc1234567/check-runs":
            return httpx.Response(200, json={"check_runs": [{"name": "pytest", "status": "completed", "conclusion": "failure"}]})
        if path == "/repos/owner/test-repo/actions/runs":
            return httpx.Response(200, json={"workflow_runs": [{"id": 55, "conclusion": "failure"}]})
        if path == "/repos/owner/test-repo/actions/runs/55/jobs":
            return httpx.Response(200, json={"jobs": [{"id": 99, "name": "test", "conclusion": "failure"}]})
        if path == "/repos/owner/test-repo/actions/jobs/99/logs":
            return httpx.Response(404, json={"message": "Logs expired"})
        if path == "/repos/owner/test-repo/issues/7/comments":
            return httpx.Response(200, json=[{"id": 1, "user": {"login": "pr-guardian[bot]"}, "body": "<!-- pr-guardian-report -->\nReport", "created_at": "2026-11-28T00:00:00Z"}])
        if path == "/repos/rate/limit":
            return httpx.Response(429, headers={"X-RateLimit-Remaining": "0"})
        return httpx.Response(404)

    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        GITHUB_TOKEN="ghp_dummy_token_for_mock_test_12345",
        ALLOW_GITHUB_WRITE_ACTIONS=False,
        DATABASE_PATH=tmp_path / "tools.db",
    )
    transport = httpx.MockTransport(handler)
    client = GitHubClient(settings, transport=transport)
    policy = PolicyEngine(settings)
    registry = ToolRegistry(settings, policy)
    register_github_tools(registry, client, settings)

    # Read tools in GATHERING_CONTEXT
    r_repo = registry.execute(state=RunState.GATHERING_CONTEXT, tool_name="fetch_repo_metadata", raw_params={"repo": "owner/test-repo"})
    assert r_repo.output.default_branch == "main"  # type: ignore[union-attr]

    r_pr = registry.execute(state=RunState.GATHERING_CONTEXT, tool_name="fetch_pr_metadata", raw_params={"repo": "owner/test-repo", "pr_number": 7})
    assert r_pr.output.head_sha == "abc1234567"  # type: ignore[union-attr]

    r_missing = registry.execute(state=RunState.GATHERING_CONTEXT, tool_name="fetch_repo_file", raw_params={"repo": "owner/test-repo", "path": "missing.py", "ref": "abc1234567"})
    assert r_missing.output.exists is False  # type: ignore[union-attr]

    r_logs = registry.execute(state=RunState.GATHERING_CONTEXT, tool_name="fetch_ci_logs", raw_params={"repo": "owner/test-repo", "head_sha": "abc1234567"})
    assert "unavailable or expired" in r_logs.output.logs_untrusted  # type: ignore[union-attr]

    r_comments = registry.execute(state=RunState.GATHERING_CONTEXT, tool_name="fetch_agent_comments", raw_params={"repo": "owner/test-repo", "pr_number": 7})
    assert len(r_comments.output.comments) == 1  # type: ignore[union-attr]

    # Write tool blocked by policy when ALLOW_GITHUB_WRITE_ACTIONS=false
    with pytest.raises(PolicyViolationError):
        registry.execute(
            state=RunState.REPORTING,
            tool_name="post_pr_comment",
            raw_params={"repo": "owner/test-repo", "pr_number": 7, "target_branch": "pr-guardian/fix-7", "body": "hi"},
        )

    # Rate limit -> TransientToolError
    with pytest.raises(TransientToolError):
        client._request("GET", "/repos/rate/limit")
    client.close()


def test_github_get_ci_status_403_fallback_vs_401_error(tmp_path: Path) -> None:
    """Verify 403 on check-runs degrades gracefully to actions/runs, while 401 still fails."""
    from pr_guardian.agent.errors import PRGuardianError

    def _handler_403(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/check-runs"):
            return httpx.Response(403, json={"message": "Resource not accessible by personal access token"})
        if req.url.path.endswith("/actions/runs"):
            return httpx.Response(200, json={"workflow_runs": [{"id": 77, "conclusion": "failure"}]})
        return httpx.Response(404)

    settings = Settings(GITHUB_ALLOWED_REPOS="owner/test-repo", DATABASE_PATH=tmp_path / "ci403.db")
    gh403 = GitHubClient(settings, transport=httpx.MockTransport(_handler_403))
    ci = gh403.get_ci_status("owner/test-repo", "abc1234")
    assert ci["failed_workflow_run_ids"] == [77]
    assert ci["checks"] == []
    gh403.close()

    def _handler_401(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Bad credentials"})

    gh401 = GitHubClient(settings, transport=httpx.MockTransport(_handler_401))
    with pytest.raises(PRGuardianError, match="401"):
        gh401.get_ci_status("owner/test-repo", "abc1234")
    gh401.close()


def test_dev_replay_and_background_worker(tmp_path: Path) -> None:
    """Simulated local dev replay + async background worker test (explicitly labeled simulated)."""
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        ALLOW_DEV_REPLAY=True,
        DATABASE_PATH=tmp_path / "replay.db",
        TRACES_DIR=tmp_path / "traces",
        WORKER_POLL_INTERVAL_SECONDS=0.05,
    )
    app = create_app(settings=settings, enable_worker=True)
    payload = _pr_payload(pr_number=12, head_sha="feedface12")

    with TestClient(app) as client:
        op_hdr = {"X-Operator-Token": app.state.container.settings.operator_api_token}
        resp = client.post(
            "/api/dev/replay-webhook",
            json=payload,
            headers={"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "replay-12", **op_hdr},
        )
        assert resp.status_code == 202
        data = resp.json()
        assert data["simulated_dev_replay"] is True
        run_id = data["run_id"]

        # Wait briefly for BackgroundWorker to pick up the job (fails/escalates cleanly without sandbox tool)
        deadline = time.monotonic() + 3.0
        state = "RECEIVED"
        while time.monotonic() < deadline:
            detail = client.get(f"/api/runs/{run_id}", headers=op_hdr).json()
            state = detail["state"]
            if state in {"COMPLETED", "FAILED", "ESCALATED", "CANCELLED"}:
                break
            time.sleep(0.05)

        assert state in {"ESCALATED", "FAILED"}
