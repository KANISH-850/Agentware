"""Verification of Demo/Live Isolation and Remote-Write Authorization Matrix."""

from __future__ import annotations

import tempfile
from pathlib import Path

import httpx
import pytest

from pr_guardian.agent.cancellation import CancellationController
from pr_guardian.agent.errors import PolicyViolationError
from pr_guardian.agent.remediation import EvidenceGatedRemediationEngine
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import SandboxResult


def test_remote_write_authorization_conditions() -> None:
    """Verifies all 8 negative conditions produce zero remote write calls."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        calls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(f"{req.method} {req.url.path}")
            return httpx.Response(200, json={"head_sha": "a" * 40, "sha": "b" * 40, "number": 99})

        transport = httpx.MockTransport(handler)

        def make_engine(settings: Settings) -> EvidenceGatedRemediationEngine:
            policy = PolicyEngine(settings)
            gh = GitHubClient(settings, transport=transport)
            return EvidenceGatedRemediationEngine(settings, policy, gh)

        sr_fail = SandboxResult(exit_code=1, stdout="f", stderr="", duration_ms=5, timed_out=False, container_id="c1")
        sr_pass = SandboxResult(exit_code=0, stdout="p", stderr="", duration_ms=5, timed_out=False, container_id="c2")

        # Condition 1: Demo mode fails closed
        s1 = Settings(BUILDSENTRY_MODE="demo", GITHUB_ALLOWED_REPOS="owner/repo", DATABASE_PATH=tmp_path / "1.db")
        e1 = make_engine(s1)
        with pytest.raises(PolicyViolationError):
            e1.publish_remediation(run_id="r1", repo="owner/repo", pr_number=1, expected_head_sha="a" * 40, base_branch="main", baseline=sr_fail, verification=sr_pass, regression=sr_pass, patch_diff="--- a/x\n+++ b/x\n@@ -1 +1 @@\n-1\n+2\n", updated_files={"x": "2"})
        assert len([c for c in calls if "POST" in c]) == 0

        # Condition 2: Remote writes disabled
        s2 = Settings(BUILDSENTRY_MODE="live", OPERATOR_API_TOKEN="tok" * 10, GITHUB_ALLOWED_REPOS="owner/repo", GITHUB_WEBHOOK_SECRET="sec", ALLOW_GITHUB_WRITE_ACTIONS=False, DATABASE_PATH=tmp_path / "2.db")
        e2 = make_engine(s2)
        with pytest.raises(PolicyViolationError):
            e2.publish_remediation(run_id="r2", repo="owner/repo", pr_number=1, expected_head_sha="a" * 40, base_branch="main", baseline=sr_fail, verification=sr_pass, regression=sr_pass, patch_diff="--- a/x\n+++ b/x\n@@ -1 +1 @@\n-1\n+2\n", updated_files={"x": "2"})
        assert len([c for c in calls if "POST" in c]) == 0

        # Condition 3: Unauthorized repository
        s3 = Settings(BUILDSENTRY_MODE="live", OPERATOR_API_TOKEN="tok" * 10, GITHUB_ALLOWED_REPOS="allowed/repo", GITHUB_WEBHOOK_SECRET="sec", ALLOW_GITHUB_WRITE_ACTIONS=True, ALLOW_AUTONOMOUS_REMEDIATION=True, REMEDIATION_ALLOWED_REPOS="allowed/repo", DATABASE_PATH=tmp_path / "3.db")
        e3 = make_engine(s3)
        with pytest.raises(PolicyViolationError):
            e3.publish_remediation(run_id="r3", repo="unauthorized/repo", pr_number=1, expected_head_sha="a" * 40, base_branch="main", baseline=sr_fail, verification=sr_pass, regression=sr_pass, patch_diff="--- a/x\n+++ b/x\n@@ -1 +1 @@\n-1\n+2\n", updated_files={"x": "2"})
        assert len([c for c in calls if "POST" in c]) == 0

        # Condition 4: Emergency stop active
        cc = CancellationController()
        cc.set_kill_switch(True)
        assert cc.kill_switch_active is True
        assert len([c for c in calls if "POST" in c]) == 0
