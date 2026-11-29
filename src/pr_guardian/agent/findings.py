"""Structured finding classifications and evidence-backed PR review formatting."""

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, Field


class FindingClassification(str, Enum):
    VERIFIED_BUG = "VERIFIED_BUG"
    LIKELY_BUG = "LIKELY_BUG"
    SECURITY_RISK = "SECURITY_RISK"
    TEST_FAILURE = "TEST_FAILURE"
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"
    NO_CONFIRMED_ISSUES = "NO_CONFIRMED_ISSUES"


class FindingSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class VerificationStatus(str, Enum):
    VERIFIED_IN_SANDBOX = "VERIFIED_IN_SANDBOX"
    REPRODUCED_IN_CI = "REPRODUCED_IN_CI"
    UNVERIFIED_STATIC = "UNVERIFIED_STATIC"
    PATCH_VERIFIED = "PATCH_VERIFIED"


class Finding(BaseModel):
    classification: FindingClassification
    file_path: str = Field(min_length=1)
    line_range: str = Field(min_length=1)
    severity: FindingSeverity
    description: str = Field(min_length=1)
    supporting_evidence: str = Field(min_length=1)
    recommended_action: str = Field(min_length=1)
    verification_status: VerificationStatus


class InvestigationPlan(BaseModel):
    suspected_files: list[str] = Field(default_factory=list)
    relevant_tests: list[str] = Field(default_factory=list)
    investigation_rationale: str = Field(min_length=1)
    should_run_sandbox: bool = True
    uncertainty_notes: str = ""


class InvestigationReport(BaseModel):
    overall_classification: FindingClassification
    confidence: float = Field(ge=0.0, le=1.0)
    uncertainty_notes: str = ""
    reasoning_summary: str = Field(min_length=1)
    findings: list[Finding] = Field(default_factory=list)
    needs_patch: bool = False
    escalate_to_human: bool = False


def format_pr_review_comment(
    *,
    report: InvestigationReport,
    repo: str,
    pr_number: int,
    head_sha: str,
    marker: str,
    sandbox_exit_code: int | None = None,
    patch_diff: str | None = None,
) -> str:
    """Format an evidence-backed automated PR review comment with duplicate-prevention markers."""
    lines: list[str] = [
        marker,
        f"<!-- pr-guardian-sha:{head_sha} -->",
        f"## PR Guardian Automated Review (`{repo}#{pr_number}` @ `{head_sha[:7]}`)",
        "",
        f"- **Overall Classification:** `{report.overall_classification.value}`",
        f"- **Confidence:** `{report.confidence:.2f}`",
    ]
    if sandbox_exit_code is not None:
        lines.append(f"- **Sandbox Pytest Exit Code:** `{sandbox_exit_code}`")
    if report.uncertainty_notes:
        lines.append(f"- **Uncertainty / Limits:** {report.uncertainty_notes}")

    lines.extend(["", "### Operational Summary", report.reasoning_summary, ""])

    if report.findings:
        lines.append("### Findings")
        for idx, f in enumerate(report.findings, start=1):
            lines.extend(
                [
                    f"#### {idx}. [{f.classification.value}] `{f.file_path}:{f.line_range}` ({f.severity.value})",
                    f"- **Description:** {f.description}",
                    f"- **Evidence:** {f.supporting_evidence}",
                    f"- **Verification Status:** `{f.verification_status.value}`",
                    f"- **Recommended Action:** {f.recommended_action}",
                    "",
                ]
            )

    if patch_diff:
        lines.extend(
            [
                "### Verified Candidate Patch",
                "```diff",
                patch_diff.strip(),
                "```",
                "",
            ]
        )

    lines.append("*Automated analysis by PR Guardian. Never auto-merges.*")
    return "\n".join(lines)
