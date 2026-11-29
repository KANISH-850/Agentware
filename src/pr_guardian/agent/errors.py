"""Typed error hierarchy and bounded retry helpers."""

from __future__ import annotations

from dataclasses import dataclass


class PRGuardianError(Exception):
    """Base exception for PR Guardian."""


class PolicyViolationError(PRGuardianError):
    """Raised when a programmatic safety policy denies an action or input."""


class RunCancelledError(PRGuardianError):
    """Raised when a run is cancelled via cancellation token or global kill switch."""


class RunTimeoutError(PRGuardianError):
    """Raised when a run exceeds its maximum allowed execution duration."""


class BudgetExhaustedError(PRGuardianError):
    """Raised when step, retry, or model usage limits are exceeded."""


class DuplicateJobError(PRGuardianError):
    """Raised when an active/queued job already exists for the same PR and commit SHA."""


class TransientToolError(PRGuardianError):
    """Recoverable error from a tool call that may be retried up to max_retries."""


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded retry configuration."""

    max_retries: int = 2

    def can_retry(self, attempt: int) -> bool:
        """Return True if `attempt` (0-indexed failure count) is within retry budget."""
        return attempt < self.max_retries
