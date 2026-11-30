"""Official GitHub REST API client with reliability, rate-limit, and truncation handling."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import contextvars
import time
from typing import Any

import httpx

from pr_guardian.agent.cancellation import get_current_cancellation_token
from pr_guardian.agent.errors import (
    PolicyViolationError,
    PRGuardianError,
    RunCancelledError,
    TransientToolError,
)
from pr_guardian.config import Settings

_TRUSTED_LIVE_ORIGINS = frozenset({"live_manual", "live_webhook"})
_execution_origin_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "pr_guardian_execution_origin", default=None
)


def set_execution_origin(origin: str | None) -> contextvars.Token[str | None]:
    return _execution_origin_var.set(origin)


def reset_execution_origin(token: contextvars.Token[str | None]) -> None:
    _execution_origin_var.reset(token)


class GitHubNotFoundError(PRGuardianError):
    """Raised when a GitHub resource (repo, PR, file, branch, or logs) is missing (404/410)."""


class GitHubClient:
    """Least-privilege GitHub REST API v3 client. Never implements PR merge."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        headers: dict[str, str] = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "PR-Guardian/0.1.0",
        }
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"

        self._client = httpx.Client(
            base_url=settings.github_api_base_url.rstrip("/"),
            headers=headers,
            timeout=settings.github_api_timeout_seconds,
            transport=transport,
            follow_redirects=True,
        )

    def close(self) -> None:
        self._client.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        accept: str | None = None,
    ) -> httpx.Response:
        req_headers = {"Accept": accept} if accept else None
        if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            if self._settings.is_demo_mode():
                raise PolicyViolationError(
                    "DEMO_MODE_MUTATION_BLOCKED: Remote GitHub mutations are strictly prohibited in demo mode"
                )
            if self._settings.kill_switch:
                raise PolicyViolationError(
                    "KILL_SWITCH_ACTIVE: Remote GitHub mutations are blocked while kill_switch is enabled"
                )
            if not self._settings.allow_github_write_actions:
                raise PolicyViolationError(
                    "GITHUB_WRITE_DISABLED: Remote GitHub mutations require ALLOW_GITHUB_WRITE_ACTIONS=true"
                )
            origin = _execution_origin_var.get()
            if origin not in _TRUSTED_LIVE_ORIGINS:
                raise PolicyViolationError(
                    f"UNTRUSTED_EXECUTION_ORIGIN: Remote GitHub mutation requires trusted live provenance, got '{origin}'"
                )
            is_remediation_op = (
                "/git/refs" in path
                or "/contents/" in path
                or path.rstrip("/").endswith("/pulls")
            )
            if is_remediation_op and not self._settings.allow_autonomous_remediation:
                raise PolicyViolationError(
                    "AUTONOMOUS_REMEDIATION_DISABLED: Remediation mutations require ALLOW_AUTONOMOUS_REMEDIATION=true"
                )
            parts = [p for p in path.split("/") if p]
            if len(parts) >= 3 and parts[0] == "repos":
                target_repo = f"{parts[1]}/{parts[2]}"
                allowed = {r.strip().lower() for r in self._settings.github_allowed_repos if r.strip()}
                if target_repo.lower() not in allowed:
                    raise PolicyViolationError(
                        f"UNAUTHORIZED_REPO_MUTATION: Repository '{target_repo}' is not in GITHUB_ALLOWED_REPOS"
                    )
                if is_remediation_op:
                    rem_allowed = {
                        r.strip().lower() for r in self._settings.remediation_allowed_repos if r.strip()
                    }
                    if target_repo.lower() not in rem_allowed:
                        raise PolicyViolationError(
                            f"UNAUTHORIZED_REMEDIATION_REPO: Repository '{target_repo}' is not in REMEDIATION_ALLOWED_REPOS"
                        )
        token = get_current_cancellation_token()
        if token is not None and token.is_cancelled:
            raise RunCancelledError(token.reason or "GitHub HTTP request cancelled")

        def _do_request() -> httpx.Response:
            return self._client.request(
                method,
                path,
                params=params,
                json=json_body,
                headers=req_headers,
            )

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_do_request)
        deadline = time.monotonic() + self._settings.github_api_timeout_seconds + 1.0
        try:
            while True:
                if token is not None and token.is_cancelled:
                    future.cancel()
                    raise RunCancelledError(token.reason or f"GitHub HTTP {method} {path} cancelled while pending")
                if time.monotonic() > deadline:
                    future.cancel()
                    raise TransientToolError(f"GitHub API timeout on {method} {path}")
                try:
                    resp = future.result(timeout=0.05)
                    break
                except FuturesTimeoutError:
                    continue
        except httpx.TimeoutException as exc:
            raise TransientToolError(f"GitHub API timeout on {method} {path}") from exc
        except httpx.RequestError as exc:
            raise TransientToolError(f"GitHub API network error on {method} {path}") from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        if resp.status_code in {429, 500, 502, 503, 504}:
            raise TransientToolError(
                f"GitHub API temporary error {resp.status_code} on {method} {path}"
            )
        if resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
            raise TransientToolError("GitHub API rate limit exhausted")
        if resp.status_code in {404, 410}:
            raise GitHubNotFoundError(f"GitHub resource not found ({resp.status_code}): {path}")
        if resp.status_code >= 400:
            raise PRGuardianError(f"GitHub API error {resp.status_code} on {method} {path}")

        return resp

    def get_repository(self, repo: str) -> dict[str, Any]:
        resp = self._request("GET", f"/repos/{repo}")
        data = resp.json()
        return {
            "full_name": data.get("full_name", repo),
            "default_branch": data.get("default_branch", "main"),
            "private": bool(data.get("private", False)),
            "archived": bool(data.get("archived", False)),
        }

    def get_pull_request(self, repo: str, pr_number: int) -> dict[str, Any]:
        resp = self._request("GET", f"/repos/{repo}/pulls/{pr_number}")
        data = resp.json()
        head = data.get("head") or {}
        base = data.get("base") or {}
        head_repo = (head.get("repo") or {}).get("full_name") or repo
        return {
            "number": int(data.get("number", pr_number)),
            "title": str(data.get("title") or ""),
            "body": str(data.get("body") or ""),
            "state": str(data.get("state") or ""),
            "head_sha": str(head.get("sha") or ""),
            "head_branch": str(head.get("ref") or ""),
            "base_branch": str(base.get("ref") or "main"),
            "is_fork": str(head_repo).lower() != repo.lower(),
            "changed_files": int(data.get("changed_files", 0)),
        }

    def get_pull_request_files(self, repo: str, pr_number: int) -> dict[str, Any]:
        resp = self._request("GET", f"/repos/{repo}/pulls/{pr_number}/files", params={"per_page": 100})
        files = resp.json()
        changed_files: list[str] = []
        diff_chunks: list[str] = []
        total_bytes = 0
        truncated = False
        max_bytes = self._settings.max_diff_bytes

        for entry in files:
            filename = str(entry.get("filename") or "")
            if filename:
                changed_files.append(filename)
            patch = str(entry.get("patch") or "")
            if not patch:
                continue
            chunk = f"--- a/{filename}\n+++ b/{filename}\n{patch}\n"
            chunk_bytes = len(chunk.encode("utf-8", errors="replace"))
            if total_bytes + chunk_bytes > max_bytes:
                truncated = True
                break
            diff_chunks.append(chunk)
            total_bytes += chunk_bytes

        return {
            "changed_files": changed_files,
            "diff": "\n".join(diff_chunks),
            "truncated": truncated,
        }

    def get_file_content(self, repo: str, path: str, ref: str) -> dict[str, Any]:
        """Fetch file pinned to `ref` (head SHA). Returns missing=True if 404."""
        clean_path = path.lstrip("/")
        try:
            resp = self._request("GET", f"/repos/{repo}/contents/{clean_path}", params={"ref": ref})
        except GitHubNotFoundError:
            return {"path": clean_path, "ref": ref, "exists": False, "content": "", "truncated": False}

        data = resp.json()
        raw_b64 = str(data.get("content") or "")
        encoding = str(data.get("encoding") or "")
        if encoding == "base64" and raw_b64:
            decoded = base64.b64decode(raw_b64).decode("utf-8", errors="replace")
        else:
            decoded = raw_b64

        encoded = decoded.encode("utf-8", errors="replace")
        truncated = len(encoded) > self._settings.max_input_bytes
        if truncated:
            decoded = encoded[: self._settings.max_input_bytes].decode("utf-8", errors="ignore")

        return {
            "path": clean_path,
            "ref": ref,
            "exists": True,
            "sha": data.get("sha"),
            "content": decoded,
            "truncated": truncated,
        }

    def get_ci_status(self, repo: str, head_sha: str) -> dict[str, Any]:
        failed_checks: list[str] = []
        all_checks: list[dict[str, Any]] = []
        try:
            resp = self._request("GET", f"/repos/{repo}/commits/{head_sha}/check-runs")
            check_runs = resp.json().get("check_runs") or []
            for cr in check_runs:
                name = str(cr.get("name") or "")
                conclusion = str(cr.get("conclusion") or "")
                status = str(cr.get("status") or "")
                all_checks.append({"name": name, "status": status, "conclusion": conclusion})
                if conclusion.lower() in {"failure", "timed_out", "action_required"}:
                    failed_checks.append(name)
        except PRGuardianError as exc:
            if "403" not in str(exc):
                raise

        wf_resp = self._request("GET", f"/repos/{repo}/actions/runs", params={"head_sha": head_sha})
        workflow_runs = wf_resp.json().get("workflow_runs") or []
        failed_workflow_ids = [
            int(wf["id"])
            for wf in workflow_runs
            if str(wf.get("conclusion") or "").lower() == "failure" and wf.get("id") is not None
        ]
        return {
            "head_sha": head_sha,
            "failed_checks": failed_checks,
            "failed_workflow_run_ids": failed_workflow_ids,
            "checks": all_checks,
        }

    def get_failed_job_logs(self, repo: str, head_sha: str) -> dict[str, Any]:
        """Retrieve available failed-job logs for `head_sha`, handling missing/expired logs gracefully."""
        ci = self.get_ci_status(repo, head_sha)
        log_chunks: list[str] = []
        missing_logs = False

        for run_id in ci["failed_workflow_run_ids"][:3]:
            try:
                jobs_resp = self._request("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs")
                jobs = jobs_resp.json().get("jobs") or []
                for job in jobs:
                    if str(job.get("conclusion") or "").lower() != "failure":
                        continue
                    job_id = job.get("id")
                    job_name = str(job.get("name") or f"job-{job_id}")
                    try:
                        log_resp = self._request("GET", f"/repos/{repo}/actions/jobs/{job_id}/logs")
                        log_chunks.append(f"=== {job_name} ===\n{log_resp.text}")
                    except GitHubNotFoundError:
                        missing_logs = True
                        log_chunks.append(f"=== {job_name} ===\n[Logs unavailable or expired]")
            except GitHubNotFoundError:
                missing_logs = True

        combined = "\n".join(log_chunks)
        encoded = combined.encode("utf-8", errors="replace")
        truncated = len(encoded) > self._settings.max_log_bytes
        if truncated:
            combined = encoded[: self._settings.max_log_bytes].decode("utf-8", errors="ignore")

        return {
            "failed_checks": ci["failed_checks"],
            "logs": combined,
            "missing_logs": missing_logs,
            "truncated": truncated,
        }

    def list_agent_comments(self, repo: str, pr_number: int, marker: str) -> list[dict[str, Any]]:
        resp = self._request("GET", f"/repos/{repo}/issues/{pr_number}/comments", params={"per_page": 100})
        comments = resp.json()
        return [
            {
                "id": c.get("id"),
                "user": (c.get("user") or {}).get("login"),
                "body": str(c.get("body") or ""),
                "created_at": c.get("created_at"),
            }
            for c in comments
            if marker in str(c.get("body") or "")
        ]

    # --- Permission-Controlled Write Interfaces (Phase 3+/6, never auto-merges) ---

    def post_pr_comment(self, repo: str, pr_number: int, body: str) -> dict[str, Any]:
        resp = self._request(
            "POST",
            f"/repos/{repo}/issues/{pr_number}/comments",
            json_body={"body": body},
        )
        data = resp.json()
        return {"posted": True, "comment_url": data.get("html_url")}

    def create_branch(self, repo: str, branch_name: str, sha: str) -> dict[str, Any]:
        resp = self._request(
            "POST",
            f"/repos/{repo}/git/refs",
            json_body={"ref": f"refs/heads/{branch_name}", "sha": sha},
        )
        data = resp.json()
        return {"created": True, "ref": data.get("ref"), "sha": sha}

    def get_branch(self, repo: str, branch_name: str) -> dict[str, Any] | None:
        try:
            resp = self._request("GET", f"/repos/{repo}/git/ref/heads/{branch_name}")
            return resp.json()
        except GitHubNotFoundError:
            return None

    def commit_file(
        self,
        *,
        repo: str,
        path: str,
        content: str,
        message: str,
        branch: str,
        file_sha: str | None = None,
    ) -> dict[str, Any]:
        """Commit a single validated file update to an agent-owned branch (never force-pushes)."""
        encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
        body: dict[str, Any] = {
            "message": message,
            "content": encoded,
            "branch": branch,
        }
        if file_sha:
            body["sha"] = file_sha
        resp = self._request("PUT", f"/repos/{repo}/contents/{path.lstrip('/')}", json_body=body)
        data = resp.json()
        return {"commit_sha": (data.get("commit") or {}).get("sha"), "path": path}

    def list_pull_requests(
        self,
        repo: str,
        *,
        head: str | None = None,
        state: str = "open",
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"state": state, "per_page": 30}
        if head:
            params["head"] = head
        resp = self._request("GET", f"/repos/{repo}/pulls", params=params)
        return list(resp.json())

    def create_pull_request(
        self,
        *,
        repo: str,
        title: str,
        head: str,
        base: str,
        body: str,
        draft: bool = True,
    ) -> dict[str, Any]:
        resp = self._request(
            "POST",
            f"/repos/{repo}/pulls",
            json_body={
                "title": title,
                "head": head,
                "base": base,
                "body": body,
                "draft": draft,
            },
        )
        data = resp.json()
        return {
            "number": data.get("number"),
            "html_url": data.get("html_url"),
            "draft": bool(data.get("draft", draft)),
        }
