"""Evidence-Gated Autonomous Remediation Engine with GitHub state reconciliation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pr_guardian.agent.cancellation import CancellationToken
from pr_guardian.agent.errors import PolicyViolationError, RunCancelledError, TransientToolError
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient, reset_execution_origin, set_execution_origin
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import SandboxResult


@dataclass(frozen=True)
class RemediationOutcome:
    """Result of an evidence-gated remediation publication attempt."""

    published: bool
    branch_name: str | None = None
    commit_sha: str | None = None
    pr_url: str | None = None
    pr_number: int | None = None
    reconciled_existing: bool = False
    reason: str = ""


class EvidenceGatedRemediationEngine:
    """Publishes draft remediation PRs only when all tests pass and policy/SHA checks hold."""

    def __init__(
        self,
        settings: Settings,
        policy: PolicyEngine,
        github: GitHubClient,
    ) -> None:
        self._settings = settings
        self._policy = policy
        self._github = github

    def verify_evidence_gate(
        self,
        *,
        baseline: SandboxResult,
        verification: SandboxResult,
        regression: SandboxResult,
        patch_diff: str,
    ) -> None:
        """Verify before/after test evidence and deterministic patch policy."""
        if baseline.exit_code == 0:
            raise PolicyViolationError("Baseline tests did not fail; remediation not warranted")
        if verification.exit_code != 0 or verification.timed_out:
            raise PolicyViolationError("Candidate patch failed verification tests")
        if regression.exit_code != 0 or regression.timed_out:
            raise PolicyViolationError("Candidate patch failed regression test suite")
        patch_dec = self._policy.validate_patch(patch_diff)
        if not patch_dec.allowed:
            raise PolicyViolationError(f"{patch_dec.rule_id}: {patch_dec.reason}")

    def publish_remediation(
        self,
        *,
        run_id: str,
        repo: str,
        pr_number: int,
        expected_head_sha: str,
        base_branch: str,
        baseline: SandboxResult,
        verification: SandboxResult,
        regression: SandboxResult,
        patch_diff: str,
        updated_files: dict[str, str],
        cancellation_token: CancellationToken | None = None,
        execution_origin: str | None = None,
    ) -> RemediationOutcome:
        """Confirm SHA currency, create agent branch, commit validated files, and open draft PR."""
        self._check_not_cancelled(cancellation_token)

        # DEFECT 1 FIX: Demo mode unconditionally prohibits all real remote mutations
        if self._settings.is_demo_mode():
            raise PolicyViolationError(
                "DEMO_MODE_MUTATION_BLOCKED: Real GitHub mutations (branches, commits, PRs) are strictly blocked in demo mode"
            )

        # DEFECT 7 FIX: Explicit allowlist for trusted live execution provenance
        if execution_origin not in {"live_manual", "live_webhook"}:
            raise PolicyViolationError(
                f"UNTRUSTED_EXECUTION_ORIGIN: Remote mutations require trusted live origin, got '{execution_origin}'"
            )

        rem_dec = self._policy.validate_remediation_allowed(repo)
        if not rem_dec.allowed:
            raise PolicyViolationError(f"{rem_dec.rule_id}: {rem_dec.reason}")

        origin_token = set_execution_origin(execution_origin)
        try:
            return self._publish_remediation_inner(
                run_id=run_id,
                repo=repo,
                pr_number=pr_number,
                expected_head_sha=expected_head_sha,
                base_branch=base_branch,
                baseline=baseline,
                verification=verification,
                regression=regression,
                patch_diff=patch_diff,
                updated_files=updated_files,
                cancellation_token=cancellation_token,
            )
        finally:
            reset_execution_origin(origin_token)

    def _publish_remediation_inner(
        self,
        *,
        run_id: str,
        repo: str,
        pr_number: int,
        expected_head_sha: str,
        base_branch: str,
        baseline: SandboxResult,
        verification: SandboxResult,
        regression: SandboxResult,
        patch_diff: str,
        updated_files: dict[str, str],
        cancellation_token: CancellationToken | None = None,
    ) -> RemediationOutcome:

        self.verify_evidence_gate(
            baseline=baseline,
            verification=verification,
            regression=regression,
            patch_diff=patch_diff,
        )

        # Confirm source PR head SHA is still current
        pr_meta = self._github.get_pull_request(repo, pr_number)
        current_sha = str(pr_meta.get("head_sha") or "")
        if current_sha != expected_head_sha:
            raise PolicyViolationError(
                f"Source PR head SHA changed during investigation ({expected_head_sha[:7]} -> {current_sha[:7]})"
            )

        self._check_not_cancelled(cancellation_token)

        fix_branch = f"pr-guardian/fix-pr-{pr_number}-{expected_head_sha[:7]}-{run_id[:6]}"
        branch_dec = self._policy.validate_branch_writable(fix_branch)
        if not branch_dec.allowed:
            raise PolicyViolationError(f"{branch_dec.rule_id}: {branch_dec.reason}")

        # 1. Create agent-owned branch (reconcile on ambiguous transient error)
        self._ensure_branch(repo=repo, branch=fix_branch, sha=expected_head_sha)

        # 2. Commit only validated source files
        last_commit_sha: str | None = None
        for file_path, new_content in updated_files.items():
            self._check_not_cancelled(cancellation_token)
            existing = self._github.get_file_content(repo, file_path, fix_branch)
            commit_res = self._github.commit_file(
                repo=repo,
                path=file_path,
                content=new_content,
                message=f"fix(pr-guardian): remediate verified failure for PR #{pr_number} [run {run_id[:8]}]",
                branch=fix_branch,
                file_sha=existing.get("sha") if isinstance(existing, dict) else None,
            )
            last_commit_sha = commit_res.get("commit_sha")

        # 3. Open draft remediation PR (reconcile against GitHub state on ambiguous failure)
        self._check_not_cancelled(cancellation_token)
        owner = repo.split("/")[0]
        pr_body = self._format_draft_pr_body(
            run_id=run_id,
            original_pr=pr_number,
            head_sha=expected_head_sha,
            baseline=baseline,
            verification=verification,
            regression=regression,
            patch_diff=patch_diff,
        )
        pr_res, reconciled = self._ensure_draft_pr(
            repo=repo,
            owner=owner,
            title=f"[PR Guardian] Verified fix for PR #{pr_number}",
            head=fix_branch,
            base=base_branch,
            body=pr_body,
        )
        return RemediationOutcome(
            published=True,
            branch_name=fix_branch,
            commit_sha=last_commit_sha,
            pr_url=pr_res.get("html_url"),
            pr_number=pr_res.get("number"),
            reconciled_existing=reconciled,
            reason="Draft remediation PR published with verified before/after evidence",
        )

    def _ensure_branch(self, *, repo: str, branch: str, sha: str) -> None:
        try:
            self._github.create_branch(repo, branch, sha)
        except TransientToolError:
            existing = self._github.get_branch(repo, branch)
            if existing is not None:
                return
            self._github.create_branch(repo, branch, sha)

    def _ensure_draft_pr(
        self,
        *,
        repo: str,
        owner: str,
        title: str,
        head: str,
        base: str,
        body: str,
    ) -> tuple[dict[str, Any], bool]:
        try:
            res = self._github.create_pull_request(
                repo=repo,
                title=title,
                head=head,
                base=base,
                body=body,
                draft=True,
            )
            return res, False
        except TransientToolError:
            existing = self._github.list_pull_requests(repo, head=f"{owner}:{head}", state="open")
            if existing:
                return existing[0], True
            res = self._github.create_pull_request(
                repo=repo,
                title=title,
                head=head,
                base=base,
                body=body,
                draft=True,
            )
            return res, False

    def _check_not_cancelled(self, token: CancellationToken | None) -> None:
        if self._settings.kill_switch:
            raise RunCancelledError("Global kill switch is active")
        if token is not None and token.is_cancelled:
            raise RunCancelledError(token.reason or "Cancelled before publication")

    @staticmethod
    def _format_draft_pr_body(
        *,
        run_id: str,
        original_pr: int,
        head_sha: str,
        baseline: SandboxResult,
        verification: SandboxResult,
        regression: SandboxResult,
        patch_diff: str,
    ) -> str:
        return "\n".join(
            [
                f"Automated draft remediation PR for #{original_pr} (`{head_sha[:7]}`).",
                "",
                f"- **Agent Run ID:** `{run_id}`",
                f"- **Baseline Test Exit Code:** `{baseline.exit_code}`",
                f"- **Targeted Verification Exit Code:** `{verification.exit_code}`",
                f"- **Regression Suite Exit Code:** `{regression.exit_code}`",
                "",
                "### Verified Patch",
                "```diff",
                patch_diff.strip(),
                "```",
                "",
                "*Created as a draft PR by PR Guardian. Never auto-merges.*",
            ]
        )
