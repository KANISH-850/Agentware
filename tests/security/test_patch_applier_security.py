"""Independent security tests for DockerSandbox context-matching and git apply patch applier."""

from __future__ import annotations

from pathlib import Path
import pytest

from pr_guardian.agent.errors import PolicyViolationError, TransientToolError
from pr_guardian.config import Settings
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import DockerSandbox


def test_context_patch_applier_path_traversal_blocked(tmp_path: Path) -> None:
    """Verify that context-matching patch applier strictly rejects path traversal out of staged dir."""
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "safe.py").write_text("x = 1\n", encoding="utf-8")

    # Outside target file
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("SECRET", encoding="utf-8")

    # Patch attempting to traverse out of staged directory
    malicious_patch = (
        "--- a/../secret.txt\n"
        "+++ b/../secret.txt\n"
        "@@ -1,1 +1,1 @@\n"
        "-SECRET\n"
        "+EXPLOITED\n"
    )

    applied = DockerSandbox._apply_unified_diff_by_context(staged, malicious_patch)
    assert not applied
    assert outside_file.read_text(encoding="utf-8") == "SECRET"


def test_context_patch_applier_ambiguous_context_rejected(tmp_path: Path) -> None:
    """Verify that if hunk context appears multiple times in target file, replacement is rejected."""
    staged = tmp_path / "staged"
    staged.mkdir()
    # "return False" appears twice
    (staged / "calc.py").write_text(
        "def f1():\n    return False\n\ndef f2():\n    return False\n",
        encoding="utf-8",
    )

    ambiguous_patch = (
        "--- a/calc.py\n"
        "+++ b/calc.py\n"
        "@@ -2,1 +2,1 @@\n"
        "-    return False\n"
        "+    return True\n"
    )

    applied = DockerSandbox._apply_unified_diff_by_context(staged, ambiguous_patch)
    assert not applied
    # Content must remain unmodified
    assert "return True" not in (staged / "calc.py").read_text(encoding="utf-8")


def test_context_patch_applier_unique_hunk_succeeds(tmp_path: Path) -> None:
    """Verify that unique hunk context correctly applies even if line numbers are offset."""
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "calc.py").write_text(
        "def discount(price: float) -> float:\n    if price > 100:\n        return price * 0.9\n    return price\n",
        encoding="utf-8",
    )

    # Offset hunk header (e.g. line numbers don't match exactly)
    patch_with_offset_header = (
        "--- a/calc.py\n"
        "+++ b/calc.py\n"
        "@@ -99,3 +99,3 @@\n"
        "     if price > 100:\n"
        "-        return price * 0.9\n"
        "+        return price * 0.8\n"
        "     return price\n"
    )

    applied = DockerSandbox._apply_unified_diff_by_context(staged, patch_with_offset_header)
    assert applied
    assert "return price * 0.8" in (staged / "calc.py").read_text(encoding="utf-8")
