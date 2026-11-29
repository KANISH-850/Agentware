"""Structured JSONL execution tracing and live SSE event pub/sub."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from pr_guardian.safety.redaction import redact_structure


class TraceLogger:
    """Persists sanitized execution traces as JSONL and broadcasts live events."""

    def __init__(self, traces_dir: Path, secrets: Iterable[str] = ()) -> None:
        self._traces_dir = traces_dir
        self._traces_dir.mkdir(parents=True, exist_ok=True)
        self._secrets = tuple(secrets)
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}

    def trace_path(self, run_id: str) -> Path:
        return self._traces_dir / f"{run_id}.jsonl"

    def record(self, run_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Sanitize, append to `<run_id>.jsonl`, and notify any SSE subscribers."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "run_id": run_id,
            "event_type": event_type,
            "payload": redact_structure(payload, self._secrets),
        }
        line = json.dumps(entry, ensure_ascii=False)
        with self.trace_path(run_id).open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

        for queue in self._subscribers.get(run_id, ()):
            try:
                queue.put_nowait(entry)
            except asyncio.QueueFull:
                pass
        return entry

    def read_trace(self, run_id: str) -> list[dict[str, Any]]:
        path = self.trace_path(run_id)
        if not path.exists():
            return []
        entries: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
        return entries

    def subscribe(self, run_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(run_id, []).append(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        queues = self._subscribers.get(run_id)
        if not queues:
            return
        if queue in queues:
            queues.remove(queue)
        if not queues:
            self._subscribers.pop(run_id, None)
