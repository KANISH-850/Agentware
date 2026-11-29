"""Explicit finite state machine definitions for PR Guardian runs."""

from __future__ import annotations

from enum import Enum


class RunState(str, Enum):
    """All valid execution states for a PR Guardian run."""

    RECEIVED = "RECEIVED"
    VALIDATING = "VALIDATING"
    GATHERING_CONTEXT = "GATHERING_CONTEXT"
    PLANNING = "PLANNING"
    ANALYZING = "ANALYZING"
    EXECUTING_TESTS = "EXECUTING_TESTS"
    DECIDING = "DECIDING"
    PATCHING = "PATCHING"
    VERIFYING = "VERIFYING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    ESCALATED = "ESCALATED"
    CANCELLED = "CANCELLED"


TERMINAL_STATES: frozenset[RunState] = frozenset(
    {
        RunState.COMPLETED,
        RunState.FAILED,
        RunState.ESCALATED,
        RunState.CANCELLED,
    }
)

VALID_TRANSITIONS: dict[RunState, frozenset[RunState]] = {
    RunState.RECEIVED: frozenset(
        {RunState.VALIDATING, RunState.FAILED, RunState.ESCALATED, RunState.CANCELLED}
    ),
    RunState.VALIDATING: frozenset(
        {RunState.GATHERING_CONTEXT, RunState.FAILED, RunState.ESCALATED, RunState.CANCELLED}
    ),
    RunState.GATHERING_CONTEXT: frozenset(
        {RunState.PLANNING, RunState.FAILED, RunState.ESCALATED, RunState.CANCELLED}
    ),
    RunState.PLANNING: frozenset(
        {
            RunState.ANALYZING,
            RunState.EXECUTING_TESTS,
            RunState.PATCHING,
            RunState.REPORTING,
            RunState.FAILED,
            RunState.ESCALATED,
            RunState.CANCELLED,
        }
    ),
    RunState.ANALYZING: frozenset(
        {
            RunState.PLANNING,
            RunState.EXECUTING_TESTS,
            RunState.DECIDING,
            RunState.FAILED,
            RunState.ESCALATED,
            RunState.CANCELLED,
        }
    ),
    RunState.EXECUTING_TESTS: frozenset(
        {
            RunState.DECIDING,
            RunState.ANALYZING,
            RunState.FAILED,
            RunState.ESCALATED,
            RunState.CANCELLED,
        }
    ),
    RunState.DECIDING: frozenset(
        {
            RunState.PLANNING,
            RunState.ANALYZING,
            RunState.PATCHING,
            RunState.REPORTING,
            RunState.COMPLETED,
            RunState.FAILED,
            RunState.ESCALATED,
            RunState.CANCELLED,
        }
    ),
    RunState.PATCHING: frozenset(
        {
            RunState.VERIFYING,
            RunState.DECIDING,
            RunState.FAILED,
            RunState.ESCALATED,
            RunState.CANCELLED,
        }
    ),
    RunState.VERIFYING: frozenset(
        {
            RunState.DECIDING,
            RunState.REPORTING,
            RunState.PATCHING,
            RunState.COMPLETED,
            RunState.FAILED,
            RunState.ESCALATED,
            RunState.CANCELLED,
        }
    ),
    RunState.REPORTING: frozenset(
        {RunState.COMPLETED, RunState.FAILED, RunState.ESCALATED, RunState.CANCELLED}
    ),
    RunState.COMPLETED: frozenset(),
    RunState.FAILED: frozenset(),
    RunState.ESCALATED: frozenset(),
    RunState.CANCELLED: frozenset(),
}


class InvalidStateTransitionError(ValueError):
    """Raised when an illegal state transition is attempted."""

    def __init__(self, from_state: RunState, to_state: RunState) -> None:
        self.from_state = from_state
        self.to_state = to_state
        super().__init__(f"Invalid state transition: {from_state.value} -> {to_state.value}")


def assert_valid_transition(from_state: RunState, to_state: RunState) -> None:
    """Validate that transitioning from `from_state` to `to_state` is permitted."""
    if to_state not in VALID_TRANSITIONS.get(from_state, frozenset()):
        raise InvalidStateTransitionError(from_state, to_state)
