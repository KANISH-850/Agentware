"""Integration tests for SQLite persistence, duplicate prevention, startup recovery, and FastAPI."""

from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from pr_guardian.agent.errors import DuplicateJobError
from pr_guardian.agent.states import RunState
from pr_guardian.api.app import create_app
from pr_guardian.config import Settings
from pr_guardian.storage.database import Database, RunRepository
from pr_guardian.storage.queue import JobQueue


def test_duplicate_job_prevention(tmp_path: Path) -> None:
    db = Database(tmp_path / "dup.db")
    repo = RunRepository(db)
    queue = JobQueue(db)

    r1 = repo.create_run(
        repo="owner/repo",
        pr_number=10,
        head_sha="aaaa111",
        base_branch="main",
        head_branch="fix/10",
        input_ref="webhook",
    )
    j1 = queue.enqueue(run_id=r1.run_id, repo="owner/repo", pr_number=10, head_sha="aaaa111")

    r2 = repo.create_run(
        repo="owner/repo",
        pr_number=10,
        head_sha="aaaa111",
        base_branch="main",
        head_branch="fix/10",
        input_ref="webhook",
    )
    try:
        queue.enqueue(run_id=r2.run_id, repo="owner/repo", pr_number=10, head_sha="aaaa111")
        assert False, "Expected DuplicateJobError"
    except DuplicateJobError:
        pass

    # Once finished, a new job for the same PR+SHA is allowed
    queue.mark_finished(j1.job_id, "COMPLETED")
    j2 = queue.enqueue(run_id=r2.run_id, repo="owner/repo", pr_number=10, head_sha="aaaa111")
    assert j2.status == "QUEUED"


def test_startup_recovery_and_fastapi_endpoints(tmp_path: Path) -> None:
    db_path = tmp_path / "api_demo.db"
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/repo",
        DATABASE_PATH=db_path,
        TRACES_DIR=tmp_path / "traces",
    )

    # Simulate an interrupted in-flight run before app startup
    db = Database(db_path)
    repo = RunRepository(db)
    queue = JobQueue(db)
    crashed_run = repo.create_run(
        repo="owner/repo",
        pr_number=99,
        head_sha="deadbeef",
        base_branch="main",
        head_branch="fix/99",
        input_ref="crash_sim",
    )
    repo.transition_state(crashed_run.run_id, RunState.VALIDATING, "Started")
    crashed_job = queue.enqueue(run_id=crashed_run.run_id, repo="owner/repo", pr_number=99, head_sha="deadbeef")
    claimed = queue.claim_next()
    assert claimed is not None and claimed.job_id == crashed_job.job_id

    app = create_app(settings=settings)
    with TestClient(app) as client:
        # Verify startup recovery marked interrupted run/job as FAILED
        recovered = repo.get_run(crashed_run.run_id)
        assert recovered is not None
        assert recovered.state == RunState.FAILED
        assert "restart" in (recovered.error_message or "").lower()

        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # Create run via API
        op_hdr = {"X-Operator-Token": settings.operator_api_token}
        resp = client.post(
            "/api/runs",
            json={
                "repo": "owner/repo",
                "pr_number": 42,
                "head_sha": "1234567",
                "base_branch": "main",
                "head_branch": "fix/42",
                "execute_async": False,
            },
            headers=op_hdr,
        )
        assert resp.status_code == 201
        created = resp.json()

        # Duplicate API request returns 409 Conflict
        dup = client.post(
            "/api/runs",
            json={
                "repo": "owner/repo",
                "pr_number": 42,
                "head_sha": "1234567",
                "execute_async": False,
            },
            headers=op_hdr,
        )
        assert dup.status_code == 409

        # Get run detail
        detail = client.get(f"/api/runs/{created['run_id']}", headers=op_hdr)
        assert detail.status_code == 200
        assert detail.json()["repo"] == "owner/repo"

        # Kill switch toggle (requires operator auth)
        ks = client.post(
            "/api/kill-switch",
            json={"active": True},
            headers={"X-Operator-Token": settings.operator_api_token},
        )
        assert ks.status_code == 200
        assert ks.json()["active"] is True
