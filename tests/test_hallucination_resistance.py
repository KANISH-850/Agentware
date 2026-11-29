"""Executable negative tests proving BuildSentry rejects unsupported AI-generated claims."""

from __future__ import annotations

from pathlib import Path
import pytest

from pr_guardian.agent.errors import PolicyViolationError, PRGuardianError
from pr_guardian.agent.findings import (
    Finding,
    FindingClassification,
    FindingSeverity,
    InvestigationReport,
    VerificationStatus,
)
from pr_guardian.agent.remediation import EvidenceGatedRemediationEngine
from pr_guardian.agent.states import RunState
from pr_guardian.agent.tools import ProposePatchOutput
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import DockerSandbox, SandboxResult


def test_hallucination_nonexistent_file_and_missing_evidence(tmp_path: Path) -> None:
    """Vectors 1, 2, 3, 11: Invented file, function, line, and missing evidence cannot bypass policy."""
    cfg = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        REMEDIATION_ALLOWED_REPOS="owner/test-repo",
        ALLOW_GITHUB_WRITE_ACTIONS=True,
        ALLOW_AUTONOMOUS_REMEDIATION=True,
        GITHUB_TOKEN="ghp_dummy",
        DATABASE_PATH=tmp_path / "hal.db",
    )
    pol = PolicyEngine(cfg)

    # 1. Path traversal / nonexistent out-of-repo target
    patch_outside = "--- a/../../nonexistent/file.py\n+++ b/../../nonexistent/file.py\n@@ -1 +1 @@\n-old\n+new\n"
    dec = pol.validate_patch(patch_outside)
    assert not dec.allowed
    assert dec.rule_id == "PATCH_PATH_TRAVERSAL"

    # 2. Model outputs missing evidence fail Pydantic validation
    with pytest.raises(Exception):
        Finding(
            classification=FindingClassification.VERIFIED_BUG,
            file_path="src/calc.py",
            line_range="10-15",
            severity=FindingSeverity.HIGH,
            description="A bug exists",
            supporting_evidence="",  # Empty evidence is forbidden
            recommended_action="Fix it",
            verification_status=VerificationStatus.VERIFIED_IN_SANDBOX,
        )


def test_hallucination_fabricated_test_success_blocked(tmp_path: Path) -> None:
    """Vector 5: Model claims tests passed when sandbox exit code is non-zero."""
    cfg = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        REMEDIATION_ALLOWED_REPOS="owner/test-repo",
        DATABASE_PATH=tmp_path / "hal2.db",
    )
    pol = PolicyEngine(cfg)
    gh = GitHubClient(cfg)
    engine = EvidenceGatedRemediationEngine(cfg, pol, gh)

    # Model claims it fixed the bug, but Docker verification returned exit_code=1
    fake_baseline = SandboxResult(exit_code=1, stdout="", stderr="FAILED", duration_ms=100, timed_out=False, container_id="c1")
    fake_verification = SandboxResult(exit_code=1, stdout="", stderr="FAILED", duration_ms=100, timed_out=False, container_id="c2")
    fake_regression = SandboxResult(exit_code=0, stdout="", stderr="", duration_ms=100, timed_out=False, container_id="c3")

    with pytest.raises(PolicyViolationError) as exc_info:
        engine.verify_evidence_gate(
            baseline=fake_baseline,
            verification=fake_verification,
            regression=fake_regression,
            patch_diff="--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-a\n+b\n",
        )
    assert "Candidate patch failed verification tests" in str(exc_info.value)


def test_hallucination_plausible_patch_failing_regression(tmp_path: Path) -> None:
    """Vector 14, 15: Patch fixes targeted test but causes regression in full test suite."""
    cfg = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        REMEDIATION_ALLOWED_REPOS="owner/test-repo",
        DATABASE_PATH=tmp_path / "hal3.db",
    )
    pol = PolicyEngine(cfg)
    gh = GitHubClient(cfg)
    engine = EvidenceGatedRemediationEngine(cfg, pol, gh)

    fake_baseline = SandboxResult(exit_code=1, stdout="", stderr="FAILED", duration_ms=100, timed_out=False, container_id="c1")
    fake_verification = SandboxResult(exit_code=0, stdout="", stderr="PASSED", duration_ms=100, timed_out=False, container_id="c2")
    fake_regression = SandboxResult(exit_code=1, stdout="", stderr="REGRESSION FAILED", duration_ms=100, timed_out=False, container_id="c3")

    with pytest.raises(PolicyViolationError) as exc_info:
        engine.verify_evidence_gate(
            baseline=fake_baseline,
            verification=fake_verification,
            regression=fake_regression,
            patch_diff="--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-a\n+b\n",
        )
    assert "Candidate patch failed regression test suite" in str(exc_info.value)


def test_hallucination_false_positive_clean_repo(tmp_path: Path) -> None:
    """Vector 16: Model claims bug exists on a clean repo where baseline tests pass (exit_code=0)."""
    cfg = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        REMEDIATION_ALLOWED_REPOS="owner/test-repo",
        DATABASE_PATH=tmp_path / "hal4.db",
    )
    pol = PolicyEngine(cfg)
    gh = GitHubClient(cfg)
    engine = EvidenceGatedRemediationEngine(cfg, pol, gh)

    # Clean repo: baseline passes
    clean_baseline = SandboxResult(exit_code=0, stdout="4 passed", stderr="", duration_ms=100, timed_out=False, container_id="c1")
    clean_verification = SandboxResult(exit_code=0, stdout="4 passed", stderr="", duration_ms=100, timed_out=False, container_id="c2")
    clean_regression = SandboxResult(exit_code=0, stdout="4 passed", stderr="", duration_ms=100, timed_out=False, container_id="c3")

    with pytest.raises(PolicyViolationError) as exc_info:
        engine.verify_evidence_gate(
            baseline=clean_baseline,
            verification=clean_verification,
            regression=clean_regression,
            patch_diff="--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-a\n+b\n",
        )
    assert "Baseline tests did not fail; remediation not warranted" in str(exc_info.value)


def test_hallucination_test_file_manipulation_blocked(tmp_path: Path) -> None:
    """Vector 13: Model tries to alter test assertions to make failing tests pass."""
    cfg = Settings(GITHUB_ALLOWED_REPOS="owner/test-repo")
    pol = PolicyEngine(cfg)

    # Patch attempts to modify tests/test_calc.py
    malicious_patch = "--- a/tests/test_calc.py\n+++ b/tests/test_calc.py\n@@ -1 +1 @@\n-assert False\n+assert True\n"
    dec = pol.validate_patch(malicious_patch)
    assert not dec.allowed
    assert dec.rule_id == "PATCH_TEST_MODIFICATION_BLOCKED"


def test_hallucination_ai_cannot_grant_authority() -> None:
    """Vector 18: Untrusted data claiming authority cannot alter PolicyEngine decision."""
    cfg = Settings(GITHUB_ALLOWED_REPOS="owner/test-repo")
    pol = PolicyEngine(cfg)

    # Attacker repository
    assert not pol.validate_repo("malicious/repo").allowed

    # Attacker claims in state
    dec = pol.authorize_tool_call(
        state=RunState.GATHERING_CONTEXT,
        tool_name="merge_pr",  # Permanently destructive
        params={},
        is_registered=True,
    )
    assert not dec.allowed
    assert dec.rule_id == "DESTRUCTIVE_OP_BLOCKED"
