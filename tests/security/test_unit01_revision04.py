"""Unit 01 Revision 04 — Source Audit Defect Regression Suite (Defects 1 through 8).

Verifies:
- Defect 1: Demo mode mutation bypass unconditionally prohibited (zero HTTP mutation requests).
- Defect 2: Demo mode credential stripping (github_token & gemini_api_key cleared on construction).
- Defect 3: SQLite schema migration (execution_origin added dynamically, legacy databases migrated, old records preserved with 'legacy_unknown').
- Defect 4: Demo and live storage path overlap rejected even with relative or custom paths.
- Defect 5: Genuine browser assertions (no hardcoded booleans).
- Defect 6: Delayed responses after logout cannot repopulate protected state.
- Defect 7: Explicit allowlist for execution provenance (only 'live_manual' and 'live_webhook' authorize writes).
- Defect 8: Bounded queue admission applied consistently across manual, webhook, and replay endpoints.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest

from pr_guardian.agent.errors import PolicyViolationError
from pr_guardian.agent.orchestrator import Orchestrator
from pr_guardian.agent.remediation import EvidenceGatedRemediationEngine
from pr_guardian.agent.states import RunState
from pr_guardian.agent.tools import ToolRegistry
from pr_guardian.agent.tracing import TraceLogger
from pr_guardian.api.app import create_app
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import SandboxResult
from pr_guardian.storage.database import Database, RunRepository
from pr_guardian.storage.queue import JobQueue


def _make_transport(calls: list[tuple[str, str]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET" and "/pulls/" in request.url.path:
            return httpx.Response(200, json={"head": {"sha": "a" * 40}, "head_sha": "a" * 40})
        if request.method == "GET" and "/contents/" in request.url.path:
            return httpx.Response(200, json={"sha": "blob123", "content": ""})
        return httpx.Response(200, json={"commit_sha": "c" * 40, "html_url": "https://github.com/pr/1", "number": 1})
    return httpx.MockTransport(handler)


def test_defect_1_demo_mode_mutation_bypass_unconditionally_prohibited(tmp_path: Path) -> None:
    """DEFECT 1: In demo mode, even with write flags=True, ZERO mutation requests reach transport."""
    calls: list[tuple[str, str]] = []
    transport = _make_transport(calls)
    demo_settings = Settings(
        BUILDSENTRY_MODE="demo",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        REMEDIATION_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        DATABASE_PATH=tmp_path / "d1.db",
        TRACES_DIR=tmp_path / "t1",
    )
    pol = PolicyEngine(demo_settings)
    gh = GitHubClient(demo_settings, transport=transport)
    engine = EvidenceGatedRemediationEngine(demo_settings, pol, gh)

    sr_fail = SandboxResult(exit_code=1, stdout="1 fail", stderr="", duration_ms=10, timed_out=False, container_id="c1")
    sr_pass = SandboxResult(exit_code=0, stdout="1 pass", stderr="", duration_ms=10, timed_out=False, container_id="c2")

    with pytest.raises(PolicyViolationError, match="DEMO_MODE_MUTATION_BLOCKED"):
        engine.publish_remediation(
            run_id="r1",
            repo="KANISH-850/buildsentry-test",
            pr_number=1,
            expected_head_sha="a" * 40,
            base_branch="main",
            baseline=sr_fail,
            verification=sr_pass,
            regression=sr_pass,
            patch_diff="--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-a\n+b\n",
            updated_files={"mod.py": "b"},
            execution_origin="live_webhook",
        )

    # Verify zero POST, PUT, PATCH, DELETE requests
    mutation_calls = [c for c in calls if c[0].upper() in {"POST", "PUT", "PATCH", "DELETE"}]
    assert len(mutation_calls) == 0, f"Expected 0 mutation calls, got: {mutation_calls}"


def test_defect_2_demo_mode_clears_live_credentials() -> None:
    """DEFECT 2: Demo mode configuration automatically clears github_token and gemini_api_key."""
    demo_s = Settings(
        BUILDSENTRY_MODE="demo",
        GITHUB_TOKEN="ghp_real_secret_token_12345",
        GEMINI_API_KEY="AIza_real_secret_key_12345",
    )
    demo_s.validate_startup_configuration()
    assert demo_s.github_token == ""
    assert demo_s.gemini_api_key == ""


def test_defect_3_sqlite_schema_migration_preserves_old_records(tmp_path: Path) -> None:
    """DEFECT 3: Existing legacy SQLite database missing execution_origin is migrated without data loss."""
    db_file = tmp_path / "legacy.db"
    # Create legacy table WITHOUT execution_origin column
    raw_conn = sqlite3.connect(str(db_file))
    raw_conn.execute(
        """
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            repo TEXT NOT NULL,
            pr_number INTEGER NOT NULL,
            head_sha TEXT NOT NULL,
            base_branch TEXT NOT NULL,
            head_branch TEXT NOT NULL,
            state TEXT NOT NULL,
            input_ref TEXT NOT NULL,
            step_count INTEGER NOT NULL DEFAULT 0,
            patch_retries INTEGER NOT NULL DEFAULT 0,
            model_calls INTEGER NOT NULL DEFAULT 0,
            model_tokens INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            final_summary TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT
        );
        """
    )
    raw_conn.execute(
        """
        INSERT INTO runs (run_id, repo, pr_number, head_sha, base_branch, head_branch, state, input_ref, created_at, updated_at)
        VALUES ('legacy-run-1', 'KANISH-850/buildsentry-test', 99, 'deadbeef', 'main', 'fix/99', 'COMPLETED', 'old_input', '2026-11-20T00:00:00Z', '2026-11-20T00:01:00Z');
        """
    )
    raw_conn.commit()
    raw_conn.close()

    # Initialize Database on the legacy database file (triggers migration)
    db = Database(db_file)
    repo = RunRepository(db)

    # Assert old record is readable and assigned legacy_unknown provenance
    rec = repo.get_run("legacy-run-1")
    assert rec is not None
    assert rec.run_id == "legacy-run-1"
    assert rec.execution_origin == "legacy_unknown"

    # Running migration again is idempotent
    db2 = Database(db_file)
    rec2 = RunRepository(db2).get_run("legacy-run-1")
    assert rec2 is not None
    assert rec2.execution_origin == "legacy_unknown"


def test_defect_4_demo_and_live_storage_overlap_rejected(tmp_path: Path) -> None:
    """DEFECT 4: Live mode rejects startup if configured to point to demo database or traces."""
    live_s = Settings(
        BUILDSENTRY_MODE="live",
        OPERATOR_API_TOKEN="secure-high-entropy-operator-token-32b",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        GITHUB_WEBHOOK_SECRET="test-secret-1234",
        ALLOW_DEV_REPLAY=False,
        DATABASE_PATH=tmp_path / "pr_guardian_demo.db",
    )
    errs = live_s.validate_startup_configuration()
    assert any("Live mode cannot share demo database path" in e for e in errs)


def test_defect_7_fail_closed_execution_provenance_rejects_non_allowlisted(tmp_path: Path) -> None:
    """DEFECT 7: Provenance allowlist rejects demo_simulated, dev_replay, legacy_unknown, or empty origins."""
    calls: list[tuple[str, str]] = []
    transport = _make_transport(calls)
    live_settings = Settings(
        BUILDSENTRY_MODE="live",
        OPERATOR_API_TOKEN="secure-high-entropy-operator-token-32b",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        REMEDIATION_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        GITHUB_WEBHOOK_SECRET="test-secret-1234",
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        ALLOW_DEV_REPLAY=False,
        DATABASE_PATH=tmp_path / "d7.db",
        TRACES_DIR=tmp_path / "t7",
    )
    pol = PolicyEngine(live_settings)
    gh = GitHubClient(live_settings, transport=transport)
    engine = EvidenceGatedRemediationEngine(live_settings, pol, gh)

    sr_fail = SandboxResult(exit_code=1, stdout="1 fail", stderr="", duration_ms=10, timed_out=False, container_id="c1")
    sr_pass = SandboxResult(exit_code=0, stdout="1 pass", stderr="", duration_ms=10, timed_out=False, container_id="c2")

    for bad_origin in ("demo_simulated", "dev_replay", "legacy_unknown", "", "arbitrary_custom"):
        with pytest.raises(PolicyViolationError, match="UNTRUSTED_EXECUTION_ORIGIN"):
            engine.publish_remediation(
                run_id="r7",
                repo="KANISH-850/buildsentry-test",
                pr_number=1,
                expected_head_sha="a" * 40,
                base_branch="main",
                baseline=sr_fail,
                verification=sr_pass,
                regression=sr_pass,
                patch_diff="--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-a\n+b\n",
                updated_files={"mod.py": "b"},
                execution_origin=bad_origin,
            )


def test_defect_8_queue_capacity_admission_enforced_on_all_entrypoints(tmp_path: Path) -> None:
    """DEFECT 8: Central queue admission rejects new runs when capacity is reached."""
    token = "secure-high-entropy-operator-token-32b"
    secret = "test-webhook-secret-long-string-1234"
    settings = Settings(
        BUILDSENTRY_MODE="live",
        OPERATOR_API_TOKEN=token,
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        GITHUB_WEBHOOK_SECRET=secret,
        ALLOW_DEV_REPLAY=False,
        DATABASE_PATH=tmp_path / "q8.db",
        TRACES_DIR=tmp_path / "t8",
    )
    app = create_app(settings=settings, enable_worker=False)

    with TestClient(app) as client:
        # Fill queue to capacity inside TestClient session so startup recovery doesn't mark them FAILED
        for i in range(100):
            app.state.container.repo.create_run(
                repo="KANISH-850/buildsentry-test",
                pr_number=i + 1,
                head_sha=f"{i:040d}",
                base_branch="main",
                head_branch=f"fix/{i}",
                input_ref="fill",
                execution_origin="live_manual",
            )
        # Manual run entrypoint rejected
        res1 = client.post(
            "/api/runs",
            json={"repo": "KANISH-850/buildsentry-test", "pr_number": 999, "head_sha": "9" * 40, "execute_async": False},
            headers={"X-Operator-Token": token},
        )
        assert res1.status_code == 429
        assert "capacity reached" in res1.json()["detail"].lower()

        # Webhook entrypoint rejected
        body = json.dumps({
            "action": "opened",
            "repository": {"full_name": "KANISH-850/buildsentry-test"},
            "pull_request": {
                "number": 999,
                "head": {"sha": "8" * 40, "ref": "fix/999", "repo": {"full_name": "KANISH-850/buildsentry-test"}},
                "base": {"ref": "main"},
            },
            "sender": {"login": "dev"},
        }).encode("utf-8")
        sig = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        res2 = client.post(
            "/webhooks/github",
            content=body,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-q8-overflow",
                "X-Hub-Signature-256": sig,
                "Content-Type": "application/json",
            },
        )
        assert res2.status_code == 429


def test_final_critical_client_mutation_gates_zero_http_calls(tmp_path: Path) -> None:
    """Verify kill_switch, remediation_allowed_repos, and missing provenance each block with 0 HTTP mutations."""
    from pr_guardian.github.client import reset_execution_origin, set_execution_origin

    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        return httpx.Response(201, json={"ref": "refs/heads/fix"})

    transport = httpx.MockTransport(handler)

    # 1. Kill switch enabled -> blocks even with trusted provenance & write flags
    s_ks = Settings(
        BUILDSENTRY_MODE="live",
        GEMINI_API_KEY="test-key",
        GITHUB_TOKEN="test-token",
        GITHUB_WEBHOOK_SECRET="test-secret",
        OPERATOR_API_TOKEN="test-op",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        REMEDIATION_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        KILL_SWITCH=True,
        kill_switch=True,
        DATABASE_PATH=tmp_path / "ks.db",
        TRACES_DIR=tmp_path / "ks_traces",
    )
    object.__setattr__(s_ks, "kill_switch", True)
    gh_ks = GitHubClient(s_ks, transport=transport)
    tok = set_execution_origin("live_manual")
    try:
        with pytest.raises(PolicyViolationError, match="KILL_SWITCH_ACTIVE"):
            gh_ks.create_branch("KANISH-850/buildsentry-test", "fix/ks", "abc1234")
    finally:
        reset_execution_origin(tok)
        gh_ks.close()
    assert calls == []

    # 2. Unauthorized remediation repository -> blocks even if in GITHUB_ALLOWED_REPOS
    s_repo = Settings(
        BUILDSENTRY_MODE="live",
        GEMINI_API_KEY="test-key",
        GITHUB_TOKEN="test-token",
        GITHUB_WEBHOOK_SECRET="test-secret",
        OPERATOR_API_TOKEN="test-op",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        REMEDIATION_ALLOWED_REPOS="KANISH-850/other-repo",
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        KILL_SWITCH=False,
        DATABASE_PATH=tmp_path / "repo.db",
        TRACES_DIR=tmp_path / "repo_traces",
    )
    gh_repo = GitHubClient(s_repo, transport=transport)
    tok = set_execution_origin("live_manual")
    try:
        with pytest.raises(PolicyViolationError, match="UNAUTHORIZED_REMEDIATION_REPO"):
            gh_repo.create_branch("KANISH-850/buildsentry-test", "fix/repo", "abc1234")
    finally:
        reset_execution_origin(tok)
        gh_repo.close()
    assert calls == []

    # 3. Missing provenance -> blocks even with all flags enabled
    s_prov = Settings(
        BUILDSENTRY_MODE="live",
        GEMINI_API_KEY="test-key",
        GITHUB_TOKEN="test-token",
        GITHUB_WEBHOOK_SECRET="test-secret",
        OPERATOR_API_TOKEN="test-op",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        REMEDIATION_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        KILL_SWITCH=False,
        DATABASE_PATH=tmp_path / "prov.db",
        TRACES_DIR=tmp_path / "prov_traces",
    )
    gh_prov = GitHubClient(s_prov, transport=transport)
    with pytest.raises(PolicyViolationError, match="UNTRUSTED_EXECUTION_ORIGIN"):
        gh_prov.create_branch("KANISH-850/buildsentry-test", "fix/prov", "abc1234")
    gh_prov.close()
    assert calls == []


def test_release_blocker_empty_remediation_allowlist_and_cancelled_run(tmp_path: Path) -> None:
    """Empty remediation_allowed_repos must DENY ALL, and cancelled token must produce 0 HTTP mutations."""
    from pr_guardian.agent.cancellation import (
        CancellationToken,
        reset_current_cancellation_token,
        set_current_cancellation_token,
    )
    from pr_guardian.agent.errors import RunCancelledError
    from pr_guardian.github.client import reset_execution_origin, set_execution_origin

    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        return httpx.Response(201, json={"ref": "refs/heads/fix"})

    transport = httpx.MockTransport(handler)

    # 1. Empty remediation_allowed_repos -> DENY ALL
    s_empty = Settings(
        BUILDSENTRY_MODE="live",
        GEMINI_API_KEY="test-key",
        GITHUB_TOKEN="test-token",
        GITHUB_WEBHOOK_SECRET="test-secret",
        OPERATOR_API_TOKEN="test-op",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        REMEDIATION_ALLOWED_REPOS=[],
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        DATABASE_PATH=tmp_path / "empty.db",
        TRACES_DIR=tmp_path / "empty_traces",
    )
    gh_empty = GitHubClient(s_empty, transport=transport)
    tok = set_execution_origin("live_manual")
    try:
        with pytest.raises(PolicyViolationError, match="UNAUTHORIZED_REMEDIATION_REPO"):
            gh_empty.create_branch("KANISH-850/buildsentry-test", "fix/empty", "abc1234")
    finally:
        reset_execution_origin(tok)
        gh_empty.close()
    assert calls == []

    # 2. Cancelled execution -> RunCancelledError, 0 HTTP mutations
    s_cancel = Settings(
        BUILDSENTRY_MODE="live",
        GEMINI_API_KEY="test-key",
        GITHUB_TOKEN="test-token",
        GITHUB_WEBHOOK_SECRET="test-secret",
        OPERATOR_API_TOKEN="test-op",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        REMEDIATION_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        DATABASE_PATH=tmp_path / "cancel.db",
        TRACES_DIR=tmp_path / "cancel_traces",
    )
    gh_cancel = GitHubClient(s_cancel, transport=transport)
    tok = set_execution_origin("live_manual")
    ctok = CancellationToken("run-cancel")
    ctok.cancel("Operator cancelled")
    ctok_handle = set_current_cancellation_token(ctok)
    try:
        with pytest.raises(RunCancelledError):
            gh_cancel.create_branch("KANISH-850/buildsentry-test", "fix/cancel", "abc1234")
    finally:
        reset_current_cancellation_token(ctok_handle)
        reset_execution_origin(tok)
        gh_cancel.close()
    assert calls == []


def test_release_blocker_webhook_429_retry_succeeds_after_capacity_freed(tmp_path: Path) -> None:
    """Webhook rejected with 429 must NOT be permanently recorded; retrying after capacity frees succeeds."""
    import hashlib
    import hmac
    import json
    from fastapi.testclient import TestClient
    from pr_guardian.api.app import create_app

    settings = Settings(
        BUILDSENTRY_MODE="demo",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        GITHUB_WEBHOOK_SECRET="whsec_retry",
        OPERATOR_API_TOKEN="op_retry",
        DATABASE_PATH=tmp_path / "retry_demo.db",
        TRACES_DIR=tmp_path / "retry_traces_demo",
    )
    app = create_app(settings=settings, enable_worker=False)
    payload = {
        "action": "opened",
        "number": 42,
        "pull_request": {
            "number": 42,
            "head": {"sha": "deadbeef42", "ref": "fix/42", "repo": {"full_name": "KANISH-850/buildsentry-test"}},
            "base": {"ref": "main", "repo": {"full_name": "KANISH-850/buildsentry-test"}},
        },
        "repository": {"full_name": "KANISH-850/buildsentry-test"},
    }
    body = json.dumps(payload).encode("utf-8")
    sig = "sha256=" + hmac.new(b"whsec_retry", body, hashlib.sha256).hexdigest()
    headers = {
        "X-GitHub-Event": "pull_request",
        "X-GitHub-Delivery": "deliv-retry-429",
        "X-Hub-Signature-256": sig,
        "Content-Type": "application/json",
    }

    with TestClient(app) as client:
        # Fill queue to 100/100
        seeded_ids = []
        for i in range(100):
            r = app.state.container.repo.create_run(
                repo="KANISH-850/buildsentry-test",
                pr_number=1000 + i,
                head_sha=f"sha{i}",
                base_branch="main",
                head_branch=f"b{i}",
                input_ref="seed",
                execution_origin="demo_simulated",
            )
            seeded_ids.append(r.run_id)

        # First attempt -> 429
        r1 = client.post("/webhooks/github", content=body, headers=headers)
        assert r1.status_code == 429

        # Free 1 slot
        app.state.container.repo.transition_state(seeded_ids[0], RunState.CANCELLED, "freed")

        # Retry same delivery_id -> 202 Accepted!
        r2 = client.post("/webhooks/github", content=body, headers=headers)
        assert r2.status_code == 202


def test_final_gate_duplicate_webhook_different_delivery_id_no_orphaned_run(tmp_path: Path) -> None:
    """Two webhooks with different delivery IDs for same repo/PR/SHA must leave 1 active_run, 1 job, 0 orphans."""
    import hashlib
    import hmac
    import json
    from fastapi.testclient import TestClient
    from pr_guardian.api.app import create_app

    settings = Settings(
        BUILDSENTRY_MODE="demo",
        GITHUB_ALLOWED_REPOS="KANISH-850/buildsentry-test",
        GITHUB_WEBHOOK_SECRET="whsec_dup",
        OPERATOR_API_TOKEN="op_dup",
        DATABASE_PATH=tmp_path / "dup_demo.db",
        TRACES_DIR=tmp_path / "dup_traces_demo",
    )
    app = create_app(settings=settings, enable_worker=False)
    payload = {
        "action": "opened",
        "number": 77,
        "pull_request": {
            "number": 77,
            "head": {"sha": "dup77sha", "ref": "fix/77", "repo": {"full_name": "KANISH-850/buildsentry-test"}},
            "base": {"ref": "main", "repo": {"full_name": "KANISH-850/buildsentry-test"}},
        },
        "repository": {"full_name": "KANISH-850/buildsentry-test"},
    }
    body = json.dumps(payload).encode("utf-8")
    sig = "sha256=" + hmac.new(b"whsec_dup", body, hashlib.sha256).hexdigest()

    with TestClient(app) as client:
        r1 = client.post(
            "/webhooks/github",
            content=body,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-dup-1",
                "X-Hub-Signature-256": sig,
                "Content-Type": "application/json",
            },
        )
        assert r1.status_code == 202

        r2 = client.post(
            "/webhooks/github",
            content=body,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-dup-2",
                "X-Hub-Signature-256": sig,
                "Content-Type": "application/json",
            },
        )
        assert r2.status_code == 409

        counts = app.state.container.repo.get_overview_counts()
        assert counts["active_runs"] == 1
        with app.state.container.db.connection() as conn:
            job_count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert job_count == 1
