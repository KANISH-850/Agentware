"""GitHub webhook HMAC-SHA256 signature verification and event parsing."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ParsedWebhookEvent:
    """Normalized PR Guardian trigger extracted from a GitHub webhook payload."""

    event_type: str
    action: str
    repo: str
    pr_number: int
    head_sha: str
    base_branch: str
    head_branch: str
    sender_login: str
    is_fork: bool
    failed_workflow_run_id: int | None = None


def verify_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret: str,
) -> bool:
    """Verify GitHub `X-Hub-Signature-256` against `raw_body` using constant-time comparison."""
    if not secret or not signature_header:
        return False
    if not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def parse_github_event(
    *,
    event_type: str,
    payload: dict[str, Any],
    bot_login: str,
) -> ParsedWebhookEvent | None:
    """Parse supported GitHub events; return None for ignored actions or bot loops."""
    sender = str((payload.get("sender") or {}).get("login") or "")
    if bot_login and sender.lower() == bot_login.lower():
        return None

    repo_obj = payload.get("repository") or {}
    repo_full_name = str(repo_obj.get("full_name") or "")
    if not repo_full_name:
        return None

    action = str(payload.get("action") or "")

    if event_type == "pull_request":
        if action not in {"opened", "reopened", "synchronize"}:
            return None
        pr = payload.get("pull_request") or {}
        pr_number = pr.get("number")
        head = pr.get("head") or {}
        base = pr.get("base") or {}
        head_sha = str(head.get("sha") or "")
        base_ref = str(base.get("ref") or "main")
        head_ref = str(head.get("ref") or "")
        head_repo = str((head.get("repo") or {}).get("full_name") or repo_full_name)
        is_fork = head_repo.lower() != repo_full_name.lower()
        if not pr_number or not head_sha:
            return None
        return ParsedWebhookEvent(
            event_type=event_type,
            action=action,
            repo=repo_full_name,
            pr_number=int(pr_number),
            head_sha=head_sha,
            base_branch=base_ref,
            head_branch=head_ref,
            sender_login=sender,
            is_fork=is_fork,
        )

    if event_type == "workflow_run":
        if action != "completed":
            return None
        wf = payload.get("workflow_run") or {}
        if str(wf.get("conclusion") or "").lower() != "failure":
            return None
        prs = wf.get("pull_requests") or []
        if not prs:
            return None
        pr0 = prs[0]
        pr_number = pr0.get("number")
        head_sha = str((pr0.get("head") or {}).get("sha") or wf.get("head_sha") or "")
        head_ref = str((pr0.get("head") or {}).get("ref") or wf.get("head_branch") or "")
        base_ref = str((pr0.get("base") or {}).get("ref") or "main")
        head_repo = str(((pr0.get("head") or {}).get("repo") or {}).get("full_name") or repo_full_name)
        if not pr_number or not head_sha:
            return None
        return ParsedWebhookEvent(
            event_type=event_type,
            action=action,
            repo=repo_full_name,
            pr_number=int(pr_number),
            head_sha=head_sha,
            base_branch=base_ref,
            head_branch=head_ref,
            sender_login=sender,
            is_fork=head_repo.lower() != repo_full_name.lower(),
            failed_workflow_run_id=wf.get("id"),
        )

    if event_type == "check_run":
        if action != "completed":
            return None
        cr = payload.get("check_run") or {}
        if str(cr.get("conclusion") or "").lower() != "failure":
            return None
        prs = cr.get("pull_requests") or []
        if not prs:
            return None
        pr0 = prs[0]
        pr_number = pr0.get("number")
        head_sha = str(cr.get("head_sha") or (pr0.get("head") or {}).get("sha") or "")
        head_ref = str((pr0.get("head") or {}).get("ref") or "")
        base_ref = str((pr0.get("base") or {}).get("ref") or "main")
        if not pr_number or not head_sha:
            return None
        return ParsedWebhookEvent(
            event_type=event_type,
            action=action,
            repo=repo_full_name,
            pr_number=int(pr_number),
            head_sha=head_sha,
            base_branch=base_ref,
            head_branch=head_ref,
            sender_login=sender,
            is_fork=False,
        )

    return None
