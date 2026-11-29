"""Persistent SQLite-backed job queue with duplicate prevention and restart recovery."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass

from pr_guardian.agent.errors import DuplicateJobError
from pr_guardian.storage.database import Database, utc_now_iso


@dataclass(frozen=True)
class JobRecord:
    job_id: str
    run_id: str
    dedupe_key: str
    repo: str
    pr_number: int
    head_sha: str
    status: str
    created_at: str
    updated_at: str


class JobQueue:
    """Durable job queue backed by SQLite."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def make_dedupe_key(repo: str, pr_number: int, head_sha: str) -> str:
        return f"{repo.strip().lower()}#{pr_number}@{head_sha.strip().lower()}"

    def enqueue(self, *, run_id: str, repo: str, pr_number: int, head_sha: str) -> JobRecord:
        """Enqueue a new PR job; raises DuplicateJobError if an active job exists."""
        job_id = str(uuid.uuid4())
        dedupe_key = self.make_dedupe_key(repo, pr_number, head_sha)
        now = utc_now_iso()
        try:
            with self._db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO jobs (
                        job_id, run_id, dedupe_key, repo, pr_number, head_sha,
                        status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'QUEUED', ?, ?)
                    """,
                    (job_id, run_id, dedupe_key, repo, pr_number, head_sha, now, now),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateJobError(
                f"Active job already exists for {dedupe_key}"
            ) from exc

        return self.get_job(job_id)  # type: ignore[return-value]

    def claim_next(self) -> JobRecord | None:
        """Atomically claim the oldest QUEUED job and mark it RUNNING."""
        now = utc_now_iso()
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'QUEUED' ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE jobs SET status = 'RUNNING', updated_at = ? WHERE job_id = ?",
                (now, row["job_id"]),
            )
            updated = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)
            ).fetchone()
        return self._row_to_job(updated) if updated else None

    def mark_finished(self, job_id: str, status: str) -> None:
        """Mark a job COMPLETED, FAILED, ESCALATED, or CANCELLED."""
        now = utc_now_iso()
        with self._db.connection() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE job_id = ?",
                (status, now, job_id),
            )

    def recover_stale_running_jobs(self) -> int:
        """On startup, mark any leftover RUNNING jobs as FAILED so dedupe locks are released."""
        now = utc_now_iso()
        with self._db.connection() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = 'FAILED', updated_at = ? WHERE status = 'RUNNING'",
                (now,),
            )
            return cur.rowcount

    def supersede_stale_jobs(self, *, repo: str, pr_number: int, new_head_sha: str) -> list[str]:
        """Mark older QUEUED jobs for the same PR with a different SHA as SUPERSEDED; return RUNNING run_ids."""
        now = utc_now_iso()
        norm_repo = repo.strip().lower()
        norm_sha = new_head_sha.strip().lower()
        running_to_cancel: list[str] = []
        with self._db.connection() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'SUPERSEDED', updated_at = ?
                WHERE lower(repo) = ? AND pr_number = ? AND lower(head_sha) != ? AND status = 'QUEUED'
                """,
                (now, norm_repo, pr_number, norm_sha),
            )
            rows = conn.execute(
                """
                SELECT run_id FROM jobs
                WHERE lower(repo) = ? AND pr_number = ? AND lower(head_sha) != ? AND status = 'RUNNING'
                """,
                (norm_repo, pr_number, norm_sha),
            ).fetchall()
            running_to_cancel = [r["run_id"] for r in rows]
        return running_to_cancel

    def cancel_all_queued(self) -> list[str]:
        """Cancel all QUEUED jobs when global kill switch is activated; return affected run_ids."""
        now = utc_now_iso()
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT run_id FROM jobs WHERE status = 'QUEUED'"
            ).fetchall()
            run_ids = [str(r["run_id"]) for r in rows]
            conn.execute(
                "UPDATE jobs SET status = 'CANCELLED', updated_at = ? WHERE status = 'QUEUED'",
                (now,),
            )
        return run_ids

    def cancel_job_for_run(self, run_id: str) -> bool:
        """Cancel a QUEUED job for a specific run_id."""
        now = utc_now_iso()
        with self._db.connection() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = 'CANCELLED', updated_at = ? WHERE run_id = ? AND status = 'QUEUED'",
                (now, run_id),
            )
            return cur.rowcount > 0

    def record_delivery(self, delivery_id: str, event_type: str, repo: str | None) -> bool:
        """Record a GitHub delivery ID; return False if already seen (duplicate)."""
        now = utc_now_iso()
        try:
            with self._db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO webhook_deliveries (delivery_id, event_type, repo, received_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (delivery_id, event_type, repo, now),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def list_jobs(self, limit: int = 50) -> list[JobRecord]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_job(r) for r in rows]

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> JobRecord:
        return JobRecord(
            job_id=row["job_id"],
            run_id=row["run_id"],
            dedupe_key=row["dedupe_key"],
            repo=row["repo"],
            pr_number=row["pr_number"],
            head_sha=row["head_sha"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
