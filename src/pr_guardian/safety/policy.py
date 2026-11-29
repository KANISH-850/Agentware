"""Deterministic policy enforcement engine (default-deny)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pr_guardian.agent.states import RunState
from pr_guardian.config import Settings


@dataclass(frozen=True)
class PolicyDecision:
    """Result of a deterministic policy evaluation."""

    allowed: bool
    reason: str
    rule_id: str


DESTRUCTIVE_OPERATIONS: frozenset[str] = frozenset(
    {
        "merge_pr",
        "auto_merge",
        "force_push",
        "delete_branch",
        "delete_repo",
        "shell_exec",
        "arbitrary_shell",
        "host_exec",
        "modify_protected_branch",
    }
)

# Default-deny map: only tools explicitly listed for a state may be invoked in that state.
DEFAULT_STATE_TOOL_ALLOWLIST: dict[RunState, frozenset[str]] = {
    RunState.GATHERING_CONTEXT: frozenset(
        {
            "fetch_pr_context",
            "fetch_repo_metadata",
            "fetch_pr_metadata",
            "fetch_pr_files",
            "fetch_repo_file",
            "fetch_ci_status",
            "fetch_ci_logs",
            "fetch_agent_comments",
        }
    ),
    RunState.ANALYZING: frozenset({"analyze_failure"}),
    RunState.EXECUTING_TESTS: frozenset({"run_sandbox_tests"}),
    RunState.PATCHING: frozenset({"propose_patch", "create_fix_branch"}),
    RunState.VERIFYING: frozenset({"run_sandbox_tests"}),
    RunState.REPORTING: frozenset({"post_pr_comment", "publish_remediation_pr"}),
}

_FORBIDDEN_PATCH_PREFIXES: tuple[str, ...] = (
    ".git/",
    ".github/",
    "/",
    "\\",
    "auth/",
    "security/",
    "deploy/",
    "k8s/",
    "terraform/",
    "helm/",
)

_FORBIDDEN_PATCH_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
    }
)

_LOCKFILE_NAMES: frozenset[str] = frozenset(
    {
        "poetry.lock",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "pipfile.lock",
        "uv.lock",
        "cargo.lock",
    }
)


class PolicyEngine:
    """Programmatic safety policy engine. Never delegates safety decisions to an LLM."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def check_kill_switch(self) -> PolicyDecision:
        if self._settings.kill_switch:
            return PolicyDecision(
                allowed=False,
                reason="Global kill switch is active",
                rule_id="KILL_SWITCH_ACTIVE",
            )
        return PolicyDecision(allowed=True, reason="Kill switch inactive", rule_id="KILL_SWITCH_OK")

    def validate_repo(self, repo_full_name: str) -> PolicyDecision:
        """Fail-closed repository allowlist check."""
        allowed = self._settings.github_allowed_repos
        if not allowed:
            return PolicyDecision(
                allowed=False,
                reason="Repository allowlist is empty (fail-closed)",
                rule_id="REPO_ALLOWLIST_EMPTY",
            )
        normalized = repo_full_name.strip().lower()
        allowed_normalized = {r.strip().lower() for r in allowed}
        if normalized not in allowed_normalized:
            return PolicyDecision(
                allowed=False,
                reason=f"Repository '{repo_full_name}' is not in GITHUB_ALLOWED_REPOS",
                rule_id="REPO_NOT_ALLOWLISTED",
            )
        return PolicyDecision(allowed=True, reason="Repository is allowlisted", rule_id="REPO_ALLOWED")

    def validate_branch_writable(self, branch_name: str) -> PolicyDecision:
        """Block writes to protected branches and require allowed branch prefixes."""
        normalized = branch_name.strip()
        if not normalized:
            return PolicyDecision(allowed=False, reason="Empty branch name", rule_id="BRANCH_EMPTY")

        protected = {b.strip().lower() for b in self._settings.protected_branches}
        if normalized.lower() in protected:
            return PolicyDecision(
                allowed=False,
                reason=f"Branch '{branch_name}' is protected and cannot be modified",
                rule_id="PROTECTED_BRANCH_BLOCKED",
            )

        prefixes = self._settings.branch_allowed_prefixes
        if prefixes and not any(normalized.startswith(p) for p in prefixes):
            return PolicyDecision(
                allowed=False,
                reason=f"Branch '{branch_name}' does not match allowed prefixes {prefixes}",
                rule_id="BRANCH_PREFIX_DENIED",
            )

        return PolicyDecision(allowed=True, reason="Branch is writable", rule_id="BRANCH_WRITABLE")

    def validate_input_size(self, label: str, content: str, max_bytes: int | None = None) -> PolicyDecision:
        limit = max_bytes if max_bytes is not None else self._settings.max_input_bytes
        actual = len(content.encode("utf-8", errors="replace"))
        if actual > limit:
            return PolicyDecision(
                allowed=False,
                reason=f"Input '{label}' size {actual} bytes exceeds limit {limit} bytes",
                rule_id="INPUT_SIZE_EXCEEDED",
            )
        return PolicyDecision(allowed=True, reason="Input size within limits", rule_id="INPUT_SIZE_OK")

    def validate_remediation_allowed(self, repo_full_name: str) -> PolicyDecision:
        """Fail-closed check that autonomous remediation is explicitly enabled for this repo."""
        if not self._settings.allow_autonomous_remediation:
            return PolicyDecision(
                allowed=False,
                reason="Autonomous remediation is disabled (ALLOW_AUTONOMOUS_REMEDIATION=false)",
                rule_id="REMEDIATION_DISABLED",
            )
        if not self._settings.allow_github_write_actions:
            return PolicyDecision(
                allowed=False,
                reason="GitHub write actions are disabled (ALLOW_GITHUB_WRITE_ACTIONS=false)",
                rule_id="GITHUB_WRITE_DISABLED",
            )
        allowed = {r.strip().lower() for r in self._settings.remediation_allowed_repos}
        if not allowed or repo_full_name.strip().lower() not in allowed:
            return PolicyDecision(
                allowed=False,
                reason=f"Repository '{repo_full_name}' is not in REMEDIATION_ALLOWED_REPOS",
                rule_id="REMEDIATION_REPO_DENIED",
            )
        return PolicyDecision(allowed=True, reason="Autonomous remediation authorized", rule_id="REMEDIATION_ALLOWED")

    def validate_patch(self, diff_text: str) -> PolicyDecision:
        """Validate unified diff patch for size, path traversal, sensitive paths, test weakening, and limits."""
        size_check = self.validate_input_size("patch_diff", diff_text, self._settings.max_diff_bytes)
        if not size_check.allowed:
            return size_check

        if "GIT binary patch" in diff_text:
            return PolicyDecision(
                allowed=False,
                reason="Binary patches are prohibited",
                rule_id="PATCH_BINARY_BLOCKED",
            )

        if "new file mode 120000" in diff_text or "120000" in [
            ln.split()[-1] for ln in diff_text.splitlines() if ln.startswith(("new file mode ", "old mode ", "new mode "))
        ]:
            return PolicyDecision(
                allowed=False,
                reason="Symlink modifications in patches are prohibited",
                rule_id="PATCH_SYMLINK_BLOCKED",
            )

        modified_files: set[str] = set()
        changed_lines = 0
        has_hunk = False

        for line in diff_text.splitlines():
            if line.startswith("@@ "):
                has_hunk = True
            elif (line.startswith("+") and not line.startswith("+++ ")) or (
                line.startswith("-") and not line.startswith("--- ")
            ):
                changed_lines += 1

            if line.startswith("+++ ") or line.startswith("--- "):
                raw_path = line[4:].strip().split("\t")[0]
                if raw_path == "/dev/null":
                    continue
                if raw_path.startswith("a/") or raw_path.startswith("b/"):
                    raw_path = raw_path[2:]
                norm = raw_path.replace("\\", "/").lower()
                if ".." in raw_path.split("/") or ".." in raw_path.split("\\"):
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Path traversal detected in patch target: '{raw_path}'",
                        rule_id="PATCH_PATH_TRAVERSAL",
                    )
                if re.match(r"^[A-Za-z]:", raw_path) or norm.startswith(_FORBIDDEN_PATCH_PREFIXES):
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Forbidden patch target path: '{raw_path}'",
                        rule_id="PATCH_FORBIDDEN_PATH",
                    )
                basename = norm.rsplit("/", 1)[-1]
                if (
                    basename in _FORBIDDEN_PATCH_FILENAMES
                    or basename.startswith(".env.")
                    or basename.endswith((".pem", ".key"))
                    or "secret" in basename
                    or "credential" in basename
                ):
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Sensitive file modification blocked: '{raw_path}'",
                        rule_id="PATCH_SENSITIVE_FILE_BLOCKED",
                    )
                if not self._settings.allow_dependency_lockfile_edits and basename in _LOCKFILE_NAMES:
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Dependency lockfile modification blocked: '{raw_path}'",
                        rule_id="PATCH_LOCKFILE_BLOCKED",
                    )
                if norm.startswith("tests/") or basename.startswith("test_") or basename.endswith("_test.py"):
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Test file modification blocked to prevent test weakening: '{raw_path}'",
                        rule_id="PATCH_TEST_MODIFICATION_BLOCKED",
                    )
                modified_files.add(raw_path)

        if not has_hunk or not modified_files:
            return PolicyDecision(
                allowed=False,
                reason="Unsupported or empty patch format (no valid unified diff hunks)",
                rule_id="PATCH_INVALID_FORMAT",
            )

        if len(modified_files) > self._settings.max_patch_files:
            return PolicyDecision(
                allowed=False,
                reason=f"Patch modifies {len(modified_files)} files, exceeding MAX_PATCH_FILES={self._settings.max_patch_files}",
                rule_id="PATCH_TOO_MANY_FILES",
            )

        if changed_lines > self._settings.max_patch_lines:
            return PolicyDecision(
                allowed=False,
                reason=f"Patch changes {changed_lines} lines, exceeding MAX_PATCH_LINES={self._settings.max_patch_lines}",
                rule_id="PATCH_TOO_MANY_LINES",
            )

        return PolicyDecision(allowed=True, reason="Patch passed safety validation", rule_id="PATCH_VALID")

    def authorize_tool_call(
        self,
        *,
        state: RunState,
        tool_name: str,
        params: dict[str, Any],
        is_registered: bool,
        is_external_write: bool = False,
        is_sandboxed: bool = True,
    ) -> PolicyDecision:
        """Default-deny authorization gate for every tool invocation."""
        ks = self.check_kill_switch()
        if not ks.allowed:
            return ks

        if tool_name in DESTRUCTIVE_OPERATIONS:
            return PolicyDecision(
                allowed=False,
                reason=f"Destructive or prohibited operation '{tool_name}' is permanently blocked",
                rule_id="DESTRUCTIVE_OP_BLOCKED",
            )

        if not is_registered:
            return PolicyDecision(
                allowed=False,
                reason=f"Tool '{tool_name}' is not in the typed tool registry",
                rule_id="TOOL_NOT_REGISTERED",
            )

        allowed_in_state = DEFAULT_STATE_TOOL_ALLOWLIST.get(state, frozenset())
        if tool_name not in allowed_in_state:
            return PolicyDecision(
                allowed=False,
                reason=f"Tool '{tool_name}' is not permitted in state '{state.value}'",
                rule_id="TOOL_DENIED_FOR_STATE",
            )

        if tool_name == "run_sandbox_tests":
            if not is_sandboxed:
                return PolicyDecision(
                    allowed=False,
                    reason="Untrusted code execution on host OS is prohibited",
                    rule_id="HOST_EXECUTION_BLOCKED",
                )
            if not self._settings.sandbox_network_disabled:
                return PolicyDecision(
                    allowed=False,
                    reason="Sandbox execution requires SANDBOX_NETWORK_DISABLED=true",
                    rule_id="SANDBOX_NETWORK_MUST_BE_DISABLED",
                )

        if is_external_write and not self._settings.allow_github_write_actions:
            return PolicyDecision(
                allowed=False,
                reason="External GitHub write actions are disabled (ALLOW_GITHUB_WRITE_ACTIONS=false)",
                rule_id="GITHUB_WRITE_DISABLED",
            )

        repo = params.get("repo")
        if isinstance(repo, str):
            repo_decision = self.validate_repo(repo)
            if not repo_decision.allowed:
                return repo_decision

        target_branch = params.get("target_branch")
        if isinstance(target_branch, str) and is_external_write and tool_name != "post_pr_comment":
            branch_decision = self.validate_branch_writable(target_branch)
            if not branch_decision.allowed:
                return branch_decision

        patch_diff = params.get("patch_diff")
        if isinstance(patch_diff, str) and patch_diff:
            patch_decision = self.validate_patch(patch_diff)
            if not patch_decision.allowed:
                return patch_decision

        return PolicyDecision(allowed=True, reason="Authorized by policy engine", rule_id="TOOL_ALLOWED")
