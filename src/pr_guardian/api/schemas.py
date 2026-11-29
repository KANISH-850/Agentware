"""Pydantic request and response schemas for the FastAPI backend."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class CreateRunRequest(BaseModel):
    repo: str = Field(min_length=3, examples=["owner/repo"])
    pr_number: int = Field(ge=1)
    head_sha: str = Field(min_length=7)
    base_branch: str = Field(default="main", min_length=1)
    head_branch: str = Field(default="fix/sample", min_length=1)
    input_ref: str = Field(default="manual_api")
    execute_async: bool = Field(default=False)


class RunResponse(BaseModel):
    run_id: str
    job_id: str | None = None
    repo: str
    pr_number: int
    head_sha: str
    base_branch: str
    head_branch: str
    state: str
    step_count: int
    patch_retries: int
    model_calls: int
    model_tokens: int
    error_message: str | None = None
    final_summary: str | None = None
    created_at: str
    updated_at: str
    completed_at: str | None = None


class RunDetailResponse(RunResponse):
    transitions: list[dict[str, Any]]
    audit_events: list[dict[str, Any]]


class KillSwitchRequest(BaseModel):
    active: bool


class KillSwitchResponse(BaseModel):
    active: bool


class ProofOfFixReceipt(BaseModel):
    """Structured proof-of-fix receipt with evidence-backed runtime data."""
    run_id: str
    repo: str
    original_pr_number: int
    original_pr_url: str
    head_sha: str
    observed_failing_tests: list[str] = Field(default_factory=list)
    root_cause_summary: str = "Unavailable"
    changed_files: list[str] = Field(default_factory=list)
    applied_patch: str | None = None
    policy_decisions: list[dict[str, Any]] = Field(default_factory=list)
    before_test_exit_code: int | None = None
    after_test_exit_code: int | None = None
    model_calls: int = 0
    model_tokens: int = 0
    estimated_cost_usd: float = 0.0
    remediation_branch: str | None = None
    remediation_pr_url: str | None = None
    remediation_pr_number: int | None = None
    remediation_commit_sha: str | None = None
    terminal_state: str
    duration_seconds: float | None = None

