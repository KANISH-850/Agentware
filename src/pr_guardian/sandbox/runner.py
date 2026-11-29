"""Isolated Docker sandbox runner for untrusted Python/Pytest repositories."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from pr_guardian.agent.cancellation import CancellationToken
from pr_guardian.agent.errors import PolicyViolationError, RunCancelledError
from pr_guardian.config import Settings
from pr_guardian.safety.policy import PolicyEngine

ALLOWED_PYTEST_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("pytest",),
    ("python", "-m", "pytest"),
)


@dataclass(frozen=True)
class SandboxResult:
    """Bounded result of an isolated Docker sandbox test run."""

    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool
    container_id: str
    supported: bool = True
    truncated: bool = False


class DockerSandbox:
    """Executes predefined Pytest commands inside disposable, network-disabled Docker containers."""

    def __init__(self, settings: Settings, policy: PolicyEngine) -> None:
        self._settings = settings
        self._policy = policy

    @staticmethod
    def validate_test_command(command: list[str]) -> list[str]:
        """Allow only predefined Pytest invocations; reject arbitrary shell commands."""
        if not command:
            raise PolicyViolationError("Empty test command")
        cmd_tuple = tuple(command)
        if not any(cmd_tuple[: len(prefix)] == prefix for prefix in ALLOWED_PYTEST_PREFIXES):
            raise PolicyViolationError(
                f"Disallowed sandbox command {command!r}; only predefined Pytest commands are permitted"
            )
        for token in command:
            if any(bad in token for bad in (";", "&&", "||", "|", "`", "$(", ">", "<")):
                raise PolicyViolationError(f"Shell metacharacter rejected in command token: {token!r}")
        return list(command)

    @staticmethod
    def is_supported_python_repo(repo_dir: Path) -> bool:
        """Return True if the workspace appears to be a Python repository."""
        if not repo_dir.exists() or not repo_dir.is_dir():
            return False
        if (repo_dir / "pyproject.toml").exists() or (repo_dir / "pytest.ini").exists():
            return True
        return any(repo_dir.rglob("*.py"))

    def run_tests(
        self,
        *,
        repo_dir: Path,
        command: list[str] | None = None,
        patch_diff: str | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> SandboxResult:
        """Run tests inside an ephemeral, network-disabled, non-root Docker container."""
        if not self._settings.sandbox_network_disabled:
            raise PolicyViolationError("SANDBOX_NETWORK_DISABLED must be true")

        validated_cmd = self.validate_test_command(command or ["pytest", "-q"])

        if not self.is_supported_python_repo(repo_dir):
            return SandboxResult(
                exit_code=2,
                stdout="",
                stderr="Unsupported repository: no Python/Pytest project detected.",
                duration_ms=0,
                timed_out=False,
                container_id="none",
                supported=False,
            )

        if patch_diff:
            patch_decision = self._policy.validate_patch(patch_diff)
            if not patch_decision.allowed:
                raise PolicyViolationError(f"{patch_decision.rule_id}: {patch_decision.reason}")

        container_name = f"pr-guardian-sbx-{uuid.uuid4().hex[:12]}"
        started = time.monotonic()

        with tempfile.TemporaryDirectory(prefix="prg_stage_") as tmp_dir:
            staged_dir = Path(tmp_dir) / "workspace"
            shutil.copytree(repo_dir, staged_dir, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))

            if patch_diff:
                self._apply_patch_to_staged_dir(staged_dir, patch_diff)

            create_cmd = [
                "docker",
                "create",
                "--name",
                container_name,
                "--network=none",
                "--user",
                "10001:10001",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "--mount",
                f"type=bind,src={staged_dir.resolve()},dst=/workspace,readonly",
                "-e",
                "PYTEST_ADDOPTS=-p no:cacheprovider",
                f"--memory={self._settings.sandbox_memory_limit}",
                f"--cpu-quota={self._settings.sandbox_cpu_quota}",
                "--pids-limit=64",
                "-w",
                "/workspace",
                self._settings.sandbox_image,
                *validated_cmd,
            ]

            created = subprocess.run(create_cmd, capture_output=True, text=True, check=False)
            if created.returncode != 0:
                raise RuntimeError(f"Failed to create sandbox container: {created.stderr.strip()}")

            try:
                proc = subprocess.Popen(
                    ["docker", "start", "-a", container_name],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )

                timed_out = False
                deadline = started + self._settings.sandbox_timeout_seconds
                while proc.poll() is None:
                    if cancellation_token and cancellation_token.is_cancelled:
                        subprocess.run(["docker", "kill", container_name], capture_output=True, check=False)
                        proc.kill()
                        raise RunCancelledError(cancellation_token.reason or "Sandbox execution cancelled")
                    if time.monotonic() > deadline:
                        timed_out = True
                        subprocess.run(["docker", "kill", container_name], capture_output=True, check=False)
                        proc.kill()
                        break
                    time.sleep(0.05)

                raw_out, raw_err = proc.communicate(timeout=5)
                duration_ms = int((time.monotonic() - started) * 1000)
                stdout_str, out_trunc = self._bound_output(raw_out)
                stderr_str, err_trunc = self._bound_output(raw_err)
                exit_code = 124 if timed_out else int(proc.returncode or 0)

                return SandboxResult(
                    exit_code=exit_code,
                    stdout=stdout_str,
                    stderr=stderr_str,
                    duration_ms=duration_ms,
                    timed_out=timed_out,
                    container_id=container_name,
                    supported=True,
                    truncated=out_trunc or err_trunc,
                )
            finally:
                subprocess.run(["docker", "rm", "-f", container_name], capture_output=True, check=False)

    def _bound_output(self, raw: bytes) -> tuple[str, bool]:
        limit = self._settings.max_log_bytes
        if len(raw) <= limit:
            return raw.decode("utf-8", errors="replace"), False
        return raw[:limit].decode("utf-8", errors="ignore") + "\n...[OUTPUT_TRUNCATED]", True

    @staticmethod
    def _apply_patch_to_staged_dir(staged_dir: Path, patch_diff: str) -> None:
        """Apply unified diff to staged directory safely (with context-matching fallback for off-by-1 hunk headers)."""
        normalized = patch_diff if patch_diff.endswith("\n") else patch_diff + "\n"
        patch_file = staged_dir.parent / "candidate.patch"
        patch_file.write_text(normalized, encoding="utf-8")
        res = subprocess.run(
            ["git", "apply", "--recount", "--whitespace=nowarn", str(patch_file)],
            cwd=str(staged_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            return
        if DockerSandbox._apply_unified_diff_by_context(staged_dir, normalized):
            return
        from pr_guardian.agent.errors import TransientToolError

        raise TransientToolError(f"Failed to apply candidate patch: {res.stderr.strip()}")

    @staticmethod
    def _apply_unified_diff_by_context(staged_dir: Path, patch_diff: str) -> bool:
        """Fallback applier that matches hunk context/removed lines uniquely in target files."""
        current_file: Path | None = None
        hunk_old: list[str] = []
        hunk_new: list[str] = []
        in_hunk = False
        applied_any = False

        def _flush_hunk() -> bool:
            nonlocal applied_any
            if current_file is None or not hunk_old:
                return True
            if not current_file.is_file():
                return False
            text = current_file.read_text(encoding="utf-8")
            old_block = "\n".join(hunk_old)
            new_block = "\n".join(hunk_new)
            if text.count(old_block) != 1:
                return False
            current_file.write_text(text.replace(old_block, new_block, 1), encoding="utf-8")
            applied_any = True
            return True

        for line in patch_diff.splitlines():
            if line.startswith("+++ "):
                if in_hunk and not _flush_hunk():
                    return False
                in_hunk = False
                hunk_old.clear()
                hunk_new.clear()
                rel = line[4:].strip().split("\t")[0]
                if rel.startswith("b/"):
                    rel = rel[2:]
                candidate = (staged_dir / rel).resolve()
                if not str(candidate).startswith(str(staged_dir.resolve())):
                    return False
                current_file = candidate
            elif line.startswith("@@ "):
                if in_hunk and not _flush_hunk():
                    return False
                in_hunk = True
                hunk_old.clear()
                hunk_new.clear()
            elif in_hunk:
                if line.startswith(" "):
                    hunk_old.append(line[1:])
                    hunk_new.append(line[1:])
                elif line.startswith("-"):
                    hunk_old.append(line[1:])
                elif line.startswith("+"):
                    hunk_new.append(line[1:])

        if in_hunk and not _flush_hunk():
            return False
        return applied_any
