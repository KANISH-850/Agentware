"""Independent Proof-of-Fix receipt verifier for BuildSentry."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any


REQUIRED_FIELDS = (
    "run_id",
    "repo",
    "pr_number",
    "head_sha",
    "terminal_state",
)


def verify_receipt_data(data: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify structural, state, hash, and before/after consistency of a Proof of Fix receipt."""
    errors: list[str] = []

    for field in REQUIRED_FIELDS:
        if field not in data or data[field] in (None, ""):
            errors.append(f"Missing required field: {field}")

    if data.get("terminal_state") != "COMPLETED":
        errors.append(f"Non-successful terminal_state: {data.get('terminal_state')}")

    patch_diff = data.get("applied_patch") or data.get("patch_diff") or ""
    patch_hash = data.get("patch_sha256") or ""
    if patch_diff and patch_hash:
        expected_hash = hashlib.sha256(patch_diff.encode("utf-8")).hexdigest()
        if patch_hash != expected_hash:
            errors.append(f"Patch hash mismatch: expected {expected_hash}, got {patch_hash}")
    elif patch_diff and not patch_hash:
        errors.append("Applied patch present without patch_sha256")

    baseline_exit = data.get("baseline_exit_code")
    verify_exit = data.get("verification_exit_code")
    if baseline_exit is not None and verify_exit is not None:
        if baseline_exit == 0 and data.get("remediation_published"):
            errors.append("Inconsistent verification: baseline passed (exit 0) yet remediation was published")
        if verify_exit != 0 and data.get("remediation_published"):
            errors.append(f"Inconsistent verification: post-patch verification failed (exit {verify_exit})")

    commit_sha = data.get("published_commit_sha")
    if commit_sha and not re.fullmatch(r"[0-9a-fA-F]{7,40}", str(commit_sha)):
        errors.append(f"Invalid published_commit_sha format: {commit_sha}")

    return len(errors) == 0, errors


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python scripts/verify_receipt.py <receipt.json>", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    ok, errors = verify_receipt_data(data)
    if ok:
        print(f"RECEIPT_VERIFIED: {path}")
        return 0
    print(f"RECEIPT_INVALID: {path}")
    for err in errors:
        print(f"  - {err}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
