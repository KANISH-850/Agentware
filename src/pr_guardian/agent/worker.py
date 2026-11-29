"""Asynchronous background worker polling the persistent SQLite job queue."""

from __future__ import annotations

import asyncio
import contextlib

from pr_guardian.agent.orchestrator import Orchestrator
from pr_guardian.storage.queue import JobQueue


class BackgroundWorker:
    """Async worker loop that claims QUEUED jobs and executes them in worker threads."""

    def __init__(
        self,
        queue: JobQueue,
        orchestrator: Orchestrator,
        poll_interval_seconds: float = 0.2,
    ) -> None:
        self._queue = queue
        self._orchestrator = orchestrator
        self._poll_interval = poll_interval_seconds
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            job = self._queue.claim_next()
            if job is not None:
                await asyncio.to_thread(self._orchestrator.execute_run, job.run_id, job.job_id)
                continue
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval)
            except asyncio.TimeoutError:
                continue
