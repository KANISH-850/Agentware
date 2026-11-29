"""Cancellation tokens and global kill-switch coordination."""

from __future__ import annotations

import contextvars
import threading
from dataclasses import dataclass, field


_CURRENT_CANCELLATION_TOKEN: contextvars.ContextVar["CancellationToken | None"] = contextvars.ContextVar(
    "current_cancellation_token", default=None
)


def set_current_cancellation_token(token: "CancellationToken | None") -> contextvars.Token["CancellationToken | None"]:
    return _CURRENT_CANCELLATION_TOKEN.set(token)


def reset_current_cancellation_token(cv_token: contextvars.Token["CancellationToken | None"]) -> None:
    _CURRENT_CANCELLATION_TOKEN.reset(cv_token)


def get_current_cancellation_token() -> "CancellationToken | None":
    """Return the CancellationToken for the currently executing run in this context."""
    return _CURRENT_CANCELLATION_TOKEN.get()


@dataclass
class CancellationToken:
    """Thread-safe per-run cancellation signal."""

    run_id: str
    _event: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _reason: str = field(default="", init=False)

    def cancel(self, reason: str = "Cancelled by user") -> None:
        """Signal cancellation with a concise reason."""
        self._reason = reason
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        """Return True if cancellation has been requested."""
        return self._event.is_set()

    @property
    def reason(self) -> str:
        """Return the cancellation reason if cancelled."""
        return self._reason


class CancellationController:
    """Registry of active run cancellation tokens plus global kill switch."""

    def __init__(self, initial_kill_switch: bool = False) -> None:
        self._lock = threading.Lock()
        self._kill_switch = initial_kill_switch
        self._tokens: dict[str, CancellationToken] = {}

    @property
    def kill_switch_active(self) -> bool:
        with self._lock:
            return self._kill_switch

    def set_kill_switch(self, active: bool) -> None:
        """Activate or deactivate the global kill switch; cancels all active runs if active."""
        with self._lock:
            self._kill_switch = active
            if active:
                for token in self._tokens.values():
                    token.cancel("Global kill switch activated")

    def create_token(self, run_id: str) -> CancellationToken:
        """Create and register a cancellation token for `run_id`."""
        with self._lock:
            token = CancellationToken(run_id=run_id)
            if self._kill_switch:
                token.cancel("Global kill switch active")
            self._tokens[run_id] = token
            return token

    def cancel_run(self, run_id: str, reason: str = "Cancelled via API") -> bool:
        """Cancel a specific active run. Returns True if a token was found."""
        with self._lock:
            token = self._tokens.get(run_id)
            if token is None:
                return False
            token.cancel(reason)
            return True

    def get_token(self, run_id: str) -> CancellationToken | None:
        """Return the active CancellationToken for `run_id`, if any."""
        with self._lock:
            return self._tokens.get(run_id)

    def release_token(self, run_id: str) -> None:
        """Unregister a finished run's token."""
        with self._lock:
            self._tokens.pop(run_id, None)
