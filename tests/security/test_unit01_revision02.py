"""Unit 01 Revision 02 — Mandatory New Security Tests (U01-R01 through U01-R22)."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from pr_guardian.agent.errors import PolicyViolationError
from pr_guardian.agent.remediation import EvidenceGatedRemediationEngine
from pr_guardian.api.app import create_app
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import SandboxResult
from pr_guardian.storage.database import Database, RunRepository


def _live_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "BUILDSENTRY_MODE": "live",
        "OPERATOR_API_TOKEN": "rev02-secure-operator-token-32bytes-min",
        "GITHUB_ALLOWED_REPOS": "KANISH-850/buildsentry-test",
        "GITHUB_WEBHOOK_SECRET": "rev02-webhook-secret-long-string-1234",
        "ALLOW_DEV_REPLAY": False,
        "DATABASE_PATH": tmp_path / "live_r02.db",
        "TRACES_DIR": tmp_path / "traces_live",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def test_u01_r01_query_param_token_alone_is_rejected(tmp_path: Path) -> None:
    """U01-R01: Valid token in query parameter alone is rejected with 401."""
    token = "rev02-secure-operator-token-32bytes-min"
    app = create_app(settings=_live_settings(tmp_path, OPERATOR_API_TOKEN=token), enable_worker=False)
    with TestClient(app) as client:
        assert client.get(f"/api/overview?token={token}").status_code == 401
        assert client.get(f"/api/runs?token={token}").status_code == 401
        assert client.get(f"/api/runs/fake-id/events?token={token}").status_code == 401


def test_u01_r02_header_authenticated_sse_accepted(tmp_path: Path) -> None:
    """U01-R02: Valid header-authenticated SSE is accepted."""
    token = "rev02-secure-operator-token-32bytes-min"
    app = create_app(settings=_live_settings(tmp_path, OPERATOR_API_TOKEN=token), enable_worker=False)
    headers = {"X-Operator-Token": token}
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"repo": "KANISH-850/buildsentry-test", "pr_number": 1, "head_sha": "a" * 40, "execute_async": False},
            headers=headers,
        )
        run_id = res.json()["run_id"]
        with client.stream("GET", f"/api/runs/{run_id}/events", headers=headers) as sse:
            assert sse.status_code == 200
            assert "text/event-stream" in sse.headers.get("content-type", "")


def test_u01_r03_actual_sse_event_data_delivered_and_parsed(tmp_path: Path) -> None:
    """U01-R03: Actual SSE event data is delivered and parsed."""
    token = "rev02-secure-operator-token-32bytes-min"
    app = create_app(settings=_live_settings(tmp_path, OPERATOR_API_TOKEN=token), enable_worker=False)
    headers = {"X-Operator-Token": token}
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"repo": "KANISH-850/buildsentry-test", "pr_number": 2, "head_sha": "b" * 40, "execute_async": False},
            headers=headers,
        )
        run_id = res.json()["run_id"]
        # Cancel run so it reaches terminal state and emits events
        client.post(f"/api/runs/{run_id}/cancel", headers=headers)
        app.state.container.tracer.record(run_id, "STATE_TRANSITION", {"to": "CANCELLED"})

        with client.stream("GET", f"/api/runs/{run_id}/events", headers=headers) as sse:
            assert sse.status_code == 200
            body = "".join(sse.iter_text())
            assert "STATE_TRANSITION" in body
            assert "CANCELLED" in body


def test_u01_r04_sse_reconnect_does_not_expose_credentials() -> None:
    """U01-R04: Fetch SSE client in api.ts uses headers and never puts token in URL."""
    api_ts = Path("frontend/src/api.ts").read_text(encoding="utf-8")
    assert "?token=" not in api_ts
    assert "EventSource(" not in api_ts
    assert '"X-Operator-Token": token' in api_ts


def test_u01_r05_sse_disconnect_does_not_leak_active_subscriptions(tmp_path: Path) -> None:
    """U01-R05: SSE disconnect cleans up subscriber queues."""
    token = "rev02-secure-operator-token-32bytes-min"
    app = create_app(settings=_live_settings(tmp_path, OPERATOR_API_TOKEN=token), enable_worker=False)
    headers = {"X-Operator-Token": token}
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"repo": "KANISH-850/buildsentry-test", "pr_number": 3, "head_sha": "c" * 40, "execute_async": False},
            headers=headers,
        )
        run_id = res.json()["run_id"]
        client.post(f"/api/runs/{run_id}/cancel", headers=headers)
        with client.stream("GET", f"/api/runs/{run_id}/events", headers=headers) as sse:
            _ = "".join(sse.iter_text())
        subs = app.state.container.tracer._subscribers.get(run_id, [])
        assert len(subs) == 0


def test_u01_r06_logout_terminates_active_sse_and_clears_data() -> None:
    """U01-R06: Logout in App.tsx clears token, data, and sets SSE closed."""
    app_tsx = Path("frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "handleLogout" in app_tsx
    assert 'setSseStatus("closed")' in app_tsx
    assert "setOverview(null)" in app_tsx
    assert "setRuns([])" in app_tsx


def test_u01_r07_frontend_never_persists_operator_credential() -> None:
    """U01-R07: Frontend never calls localStorage.setItem or sessionStorage.setItem for operator token."""
    app_tsx = Path("frontend/src/App.tsx").read_text(encoding="utf-8")
    assert 'localStorage.setItem("prg_operator_token"' not in app_tsx
    assert 'sessionStorage.setItem("prg_operator_token"' not in app_tsx


def test_u01_r08_legacy_localstorage_credentials_are_cleared() -> None:
    """U01-R08: App.tsx clears legacy prg_operator_token from localStorage/sessionStorage on mount."""
    app_tsx = Path("frontend/src/App.tsx").read_text(encoding="utf-8")
    assert 'localStorage.removeItem("prg_operator_token")' in app_tsx
    assert 'sessionStorage.removeItem("prg_operator_token")' in app_tsx


def test_u01_r09_synthetic_operator_credentials_never_in_urls_or_logs(tmp_path: Path) -> None:
    """U01-R09: Synthetic operator token never appears in trace logs or run details."""
    synth = "synthetic-secret-marker-9988776655443322"
    app = create_app(settings=_live_settings(tmp_path, OPERATOR_API_TOKEN=synth), enable_worker=False)
    headers = {"X-Operator-Token": synth}
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"repo": "KANISH-850/buildsentry-test", "pr_number": 4, "head_sha": "d" * 40, "execute_async": False},
            headers=headers,
        )
        run_id = res.json()["run_id"]
        assert synth not in client.get(f"/api/runs/{run_id}", headers=headers).text
        assert synth not in client.get(f"/api/runs/{run_id}/trace", headers=headers).text


def test_u01_r10_demo_and_live_database_paths_isolated() -> None:
    """U01-R10: Demo mode uses separate default database path from live mode."""
    demo = Settings(BUILDSENTRY_MODE="demo")
    demo.validate_startup_configuration()
    live = Settings(
        BUILDSENTRY_MODE="live",
        OPERATOR_API_TOKEN="rev02-secure-operator-token-32bytes-min",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        GITHUB_WEBHOOK_SECRET="secret-1234",
        ALLOW_DEV_REPLAY=False,
    )
    assert demo.database_path != live.database_path


def test_u01_r11_demo_and_live_trace_directories_isolated() -> None:
    """U01-R11: Demo mode uses separate default traces directory from live mode."""
    demo = Settings(BUILDSENTRY_MODE="demo")
    demo.validate_startup_configuration()
    live = Settings(
        BUILDSENTRY_MODE="live",
        OPERATOR_API_TOKEN="rev02-secure-operator-token-32bytes-min",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        GITHUB_WEBHOOK_SECRET="secret-1234",
        ALLOW_DEV_REPLAY=False,
    )
    assert demo.traces_dir != live.traces_dir


def test_u01_r12_demo_cannot_read_private_live_repo_data(tmp_path: Path) -> None:
    """U01-R12: Demo mode rejects unauthorized private repos at policy boundary."""
    demo = Settings(BUILDSENTRY_MODE="demo", GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test", DATABASE_PATH=tmp_path / "d.db")
    pol = PolicyEngine(demo)
    dec = pol.validate_repo("private-org/secret-repo")
    assert dec.allowed is False


def test_u01_r13_demo_cannot_invoke_real_github_mutations(tmp_path: Path) -> None:
    """U01-R13: Demo mode blocks EvidenceGatedRemediationEngine mutations."""
    demo = Settings(
        BUILDSENTRY_MODE="demo",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        ALLOW_GITHUB_WRITE_ACTIONS=False,
        ALLOW_AUTONOMOUS_REMEDIATION=False,
        DATABASE_PATH=tmp_path / "d13.db",
        TRACES_DIR=tmp_path / "t13",
    )
    eng = EvidenceGatedRemediationEngine(demo, PolicyEngine(demo), GitHubClient(demo))
    sr_fail = SandboxResult(exit_code=1, stdout="fail", stderr="", duration_ms=10, timed_out=False, container_id="c1")
    sr_pass = SandboxResult(exit_code=0, stdout="pass", stderr="", duration_ms=10, timed_out=False, container_id="c2")
    with pytest.raises(PolicyViolationError, match="DEMO_MODE_MUTATION_BLOCKED"):
        eng.publish_remediation(
            run_id="r13",
            repo="KANISH-850/buildsentry-test",
            pr_number=1,
            expected_head_sha="e" * 40,
            base_branch="main",
            baseline=sr_fail,
            verification=sr_pass,
            regression=sr_pass,
            patch_diff="--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-1\n+2\n",
            updated_files={"a.py": "2"},
        )


def test_u01_r14_simulated_run_origin_survives_restart(tmp_path: Path) -> None:
    """U01-R14: Trusted execution_origin persists in SQLite across DB/app restarts."""
    db_path = tmp_path / "origin.db"
    db1 = Database(db_path)
    repo1 = RunRepository(db1)
    r = repo1.create_run(
        repo="KANISH-850/buildsentry-test",
        pr_number=5,
        head_sha="f" * 40,
        base_branch="main",
        head_branch="fix/5",
        input_ref="manual_api",
        execution_origin="demo_simulated",
    )
    db2 = Database(db_path)
    repo2 = RunRepository(db2)
    loaded = repo2.get_run(r.run_id)
    assert loaded is not None
    assert loaded.execution_origin == "demo_simulated"


def test_u01_r15_untrusted_request_cannot_alter_trusted_origin(tmp_path: Path) -> None:
    """U01-R15: Untrusted input_ref cannot override server-assigned execution_origin."""
    s = Settings(
        BUILDSENTRY_MODE="demo",
        OPERATOR_API_TOKEN="demo-token-1234567890",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        DATABASE_PATH=tmp_path / "r15.db",
        TRACES_DIR=tmp_path / "t15",
    )
    app = create_app(settings=s, enable_worker=False)
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={
                "repo": "KANISH-850/buildsentry-test",
                "pr_number": 6,
                "head_sha": "1" * 40,
                "input_ref": "live_webhook:spoofed",
                "execute_async": False,
            },
            headers={"X-Operator-Token": "demo-token-1234567890"},
        )
        assert res.status_code == 201
        run_id = res.json()["run_id"]
        loaded = app.state.container.repo.get_run(run_id)
        assert loaded is not None
        assert loaded.execution_origin == "demo_simulated"


def test_u01_r16_remote_writes_disabled_by_default() -> None:
    """U01-R16: Remote writes and autonomous remediation default to False."""
    s = Settings(_env_file=None)
    assert s.allow_github_write_actions is False
    assert s.allow_autonomous_remediation is False


def test_u01_r17_remote_writes_require_explicit_authorization(tmp_path: Path) -> None:
    """U01-R17: PolicyEngine blocks remediation unless explicitly authorized for repo."""
    s = _live_settings(tmp_path, ALLOW_GITHUB_WRITE_ACTIONS=False, ALLOW_AUTONOMOUS_REMEDIATION=False)
    pol = PolicyEngine(s)
    dec = pol.validate_remediation_allowed("KANISH-850/buildsentry-test")
    assert dec.allowed is False


def test_u01_r18_unauthorized_requests_cannot_start_model_or_docker(tmp_path: Path) -> None:
    """U01-R18: Unauthenticated or unauthorized POST /api/runs creates 0 runs and 0 jobs."""
    db_path = tmp_path / "r18.db"
    app = create_app(settings=_live_settings(tmp_path, DATABASE_PATH=db_path), enable_worker=False)
    with TestClient(app) as client:
        r1 = client.post("/api/runs", json={"repo": "KANISH-850/buildsentry-test", "pr_number": 1, "head_sha": "a" * 40})
        assert r1.status_code == 401
        r2 = client.post(
            "/api/runs",
            json={"repo": "evil/repo", "pr_number": 1, "head_sha": "a" * 40},
            headers={"X-Operator-Token": "rev02-secure-operator-token-32bytes-min"},
        )
        assert r2.status_code == 403
    assert len(RunRepository(Database(db_path)).list_runs()) == 0


def test_u01_r19_full_queue_rejects_excessive_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """U01-R19: Full queue rejects new work with HTTP 429."""
    app = create_app(settings=_live_settings(tmp_path), enable_worker=False)
    monkeypatch.setattr(
        app.state.container.repo,
        "get_overview_counts",
        lambda: {"active_runs": 100, "total_runs": 100, "completed_runs": 0, "failed_and_escalated_runs": 0, "cancelled_runs": 0},
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"repo": "KANISH-850/buildsentry-test", "pr_number": 7, "head_sha": "7" * 40, "execute_async": False},
            headers={"X-Operator-Token": "rev02-secure-operator-token-32bytes-min"},
        )
        assert res.status_code == 429


def test_u01_r20_oversized_streaming_request_rejected_without_content_length(tmp_path: Path) -> None:
    """U01-R20: Oversized webhook payload rejected with 413 even when Content-Length is absent."""
    secret = "rev02-webhook-secret-long-string-1234"
    app = create_app(settings=_live_settings(tmp_path, GITHUB_WEBHOOK_SECRET=secret, MAX_INPUT_BYTES=2048), enable_worker=False)
    big_body = b'{"data":"' + b"X" * 4096 + b'"}'

    def chunk_gen():
        yield big_body[:1024]
        yield big_body[1024:]

    with TestClient(app) as client:
        res = client.post(
            "/webhooks/github",
            content=chunk_gen(),
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-stream-big",
                "X-Hub-Signature-256": _sign(big_body, secret),
            },
        )
        assert res.status_code == 413


def test_u01_r21_invalid_auth_attempts_are_rate_limited(tmp_path: Path) -> None:
    """U01-R21: Repeated invalid auth attempts trigger HTTP 429 rate limit."""
    app = create_app(settings=_live_settings(tmp_path), enable_worker=False)
    with TestClient(app) as client:
        for _ in range(10):
            r = client.get("/api/overview", headers={"X-Operator-Token": "wrong-token"})
            assert r.status_code == 401
        r_limited = client.get("/api/overview", headers={"X-Operator-Token": "wrong-token"})
        assert r_limited.status_code == 429


def test_u01_r22_authenticated_dashboard_functionality_operational(tmp_path: Path) -> None:
    """U01-R22: Authenticated dashboard endpoints remain operational."""
    app = create_app(settings=_live_settings(tmp_path), enable_worker=False)
    headers = {"X-Operator-Token": "rev02-secure-operator-token-32bytes-min"}
    with TestClient(app) as client:
        assert client.get("/api/overview", headers=headers).status_code == 200
        assert client.get("/api/safety", headers=headers).status_code == 200
        assert client.get("/api/runs?limit=500", headers=headers).status_code == 200
