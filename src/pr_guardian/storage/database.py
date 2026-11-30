"""SQLite persistence layer for runs, state transitions, audit events, and jobs."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from pr_guardian.agent.states import RunState, TERMINAL_STATES, assert_valid_transition


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    repo: str
    pr_number: int
    head_sha: str
    base_branch: str
    head_branch: str
    state: RunState
    input_ref: str
    step_count: int
    patch_retries: int
    model_calls: int
    model_tokens: int
    error_message: str | None
    final_summary: str | None
    created_at: str
    updated_at: str
    completed_at: str | None
    execution_origin: str = "legacy_unknown"


class Database:
    """Thread-safe SQLite database wrapper with schema initialization."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self._db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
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
                    completed_at TEXT,
                    execution_origin TEXT NOT NULL DEFAULT 'legacy_unknown'
                );

                CREATE TABLE IF NOT EXISTS state_transitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    from_state TEXT NOT NULL,
                    to_state TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    timestamp TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    state TEXT NOT NULL,
                    action TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    tool_name TEXT,
                    sanitized_params_json TEXT,
                    policy_decision TEXT,
                    policy_reason TEXT,
                    sanitized_result_json TEXT,
                    error TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    dedupe_key TEXT NOT NULL,
                    repo TEXT NOT NULL,
                    pr_number INTEGER NOT NULL,
                    head_sha TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_active_dedupe
                ON jobs(dedupe_key)
                WHERE status IN ('QUEUED', 'RUNNING');

                CREATE TABLE IF NOT EXISTS webhook_deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    repo TEXT,
                    received_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS system_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "execution_origin" not in cols:
                conn.execute(
                    "ALTER TABLE runs ADD COLUMN execution_origin TEXT NOT NULL DEFAULT 'legacy_unknown'"
                )


class RunRepository:
    """CRUD and state-transition persistence for PR Guardian runs."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create_run(
        self,
        *,
        repo: str,
        pr_number: int,
        head_sha: str,
        base_branch: str,
        head_branch: str,
        input_ref: str,
        run_id: str | None = None,
        execution_origin: str = "live",
    ) -> RunRecord:
        rid = run_id or str(uuid.uuid4())
        now = utc_now_iso()
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, repo, pr_number, head_sha, base_branch, head_branch,
                    state, input_ref, created_at, updated_at, execution_origin
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    repo,
                    pr_number,
                    head_sha,
                    base_branch,
                    head_branch,
                    RunState.RECEIVED.value,
                    input_ref,
                    now,
                    now,
                    execution_origin,
                ),
            )
        return self.get_run(rid)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._row_to_run(row) if row else None

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def get_system_setting(self, key: str) -> str | None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT value FROM system_settings WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None

    def set_system_setting(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO system_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def get_overview_counts(self) -> dict[str, int]:
        with self._db.connection() as conn:
            rows = conn.execute("SELECT state, COUNT(*) AS cnt FROM runs GROUP BY state").fetchall()
        counts = {r["state"]: int(r["cnt"]) for r in rows}
        terminal = {s.value for s in TERMINAL_STATES}
        active = sum(c for st, c in counts.items() if st not in terminal)
        return {
            "total_runs": sum(counts.values()),
            "active_runs": active,
            "completed_runs": counts.get(RunState.COMPLETED.value, 0),
            "failed_and_escalated_runs": counts.get(RunState.FAILED.value, 0)
            + counts.get(RunState.ESCALATED.value, 0),
            "cancelled_runs": counts.get(RunState.CANCELLED.value, 0),
        }

    def transition_state(
        self,
        run_id: str,
        to_state: RunState,
        rationale: str,
        *,
        error_message: str | None = None,
        final_summary: str | None = None,
    ) -> RunRecord:
        now = utc_now_iso()
        with self._db.connection() as conn:
            row = conn.execute("SELECT state FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(f"Run '{run_id}' not found")
            from_state = RunState(row["state"])
            assert_valid_transition(from_state, to_state)

            completed_at = now if to_state in TERMINAL_STATES else None
            conn.execute(
                """
                UPDATE runs
                SET state = ?,
                    updated_at = ?,
                    completed_at = COALESCE(?, completed_at),
                    error_message = COALESCE(?, error_message),
                    final_summary = COALESCE(?, final_summary)
                WHERE run_id = ?
                """,
                (to_state.value, now, completed_at, error_message, final_summary, run_id),
            )
            conn.execute(
                """
                INSERT INTO state_transitions (run_id, from_state, to_state, rationale, timestamp)
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, from_state.value, to_state.value, rationale, now),
            )
        return self.get_run(run_id)  # type: ignore[return-value]

    def update_counters(
        self,
        run_id: str,
        *,
        step_count: int | None = None,
        patch_retries: int | None = None,
        model_calls: int | None = None,
        model_tokens: int | None = None,
    ) -> None:
        now = utc_now_iso()
        with self._db.connection() as conn:
            conn.execute(
                """
                UPDATE runs
                SET step_count = COALESCE(?, step_count),
                    patch_retries = COALESCE(?, patch_retries),
                    model_calls = COALESCE(?, model_calls),
                    model_tokens = COALESCE(?, model_tokens),
                    updated_at = ?
                WHERE run_id = ?
                """,
                (step_count, patch_retries, model_calls, model_tokens, now, run_id),
            )

    def append_audit_event(
        self,
        *,
        run_id: str,
        actor: str,
        state: RunState,
        action: str,
        rationale: str,
        tool_name: str | None = None,
        sanitized_params: dict[str, Any] | None = None,
        policy_decision: str | None = None,
        policy_reason: str | None = None,
        sanitized_result: dict[str, Any] | None = None,
        error: str | None = None,
        retry_count: int = 0,
    ) -> None:
        now = utc_now_iso()
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO audit_events (
                    run_id, timestamp, actor, state, action, rationale,
                    tool_name, sanitized_params_json, policy_decision, policy_reason,
                    sanitized_result_json, error, retry_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    now,
                    actor,
                    state.value,
                    action,
                    rationale,
                    tool_name,
                    json.dumps(sanitized_params) if sanitized_params is not None else None,
                    policy_decision,
                    policy_reason,
                    json.dumps(sanitized_result) if sanitized_result is not None else None,
                    error,
                    retry_count,
                ),
            )

    def get_transitions(self, run_id: str) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM state_transitions WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_audit_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_events WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def recover_interrupted_runs(self) -> list[str]:
        """Safely mark any non-terminal in-flight runs from a prior process as FAILED."""
        terminal_values = tuple(s.value for s in TERMINAL_STATES)
        placeholders = ",".join("?" for _ in terminal_values)
        recovered_ids: list[str] = []
        now = utc_now_iso()
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT run_id, state FROM runs WHERE state NOT IN ({placeholders})",
                terminal_values,
            ).fetchall()
            for row in rows:
                rid = row["run_id"]
                from_state = RunState(row["state"])
                # Queued/received runs not yet started can be left if their job is QUEUED,
                # but any in-flight run is safely terminated on restart.
                if from_state == RunState.RECEIVED:
                    job = conn.execute(
                        "SELECT status FROM jobs WHERE run_id = ?", (rid,)
                    ).fetchone()
                    if job and job["status"] == "QUEUED":
                        continue
                assert_valid_transition(from_state, RunState.FAILED)
                conn.execute(
                    """
                    UPDATE runs
                    SET state = ?, updated_at = ?, completed_at = ?,
                        error_message = ?
                    WHERE run_id = ?
                    """,
                    (
                        RunState.FAILED.value,
                        now,
                        now,
                        "Interrupted by process restart before completion",
                        rid,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO state_transitions (run_id, from_state, to_state, rationale, timestamp)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (rid, from_state.value, RunState.FAILED.value, "Process restart recovery", now),
                )
                conn.execute(
                    """
                    INSERT INTO audit_events (
                        run_id, timestamp, actor, state, action, rationale, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        now,
                        "recovery",
                        RunState.FAILED.value,
                        "RECOVER_INTERRUPTED_RUN",
                        "Marked in-flight run as FAILED during safe startup",
                        "Process restarted while run was in progress",
                    ),
                )
                recovered_ids.append(rid)
        return recovered_ids

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> RunRecord:
        return RunRecord(
            run_id=row["run_id"],
            repo=row["repo"],
            pr_number=row["pr_number"],
            head_sha=row["head_sha"],
            base_branch=row["base_branch"],
            head_branch=row["head_branch"],
            state=RunState(row["state"]),
            input_ref=row["input_ref"],
            step_count=row["step_count"],
            patch_retries=row["patch_retries"],
            model_calls=row["model_calls"],
            model_tokens=row["model_tokens"],
            error_message=row["error_message"],
            final_summary=row["final_summary"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
            execution_origin=row["execution_origin"] if "execution_origin" in row.keys() else "live",
        )
