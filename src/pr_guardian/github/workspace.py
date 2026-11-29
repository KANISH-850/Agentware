"""Safe SHA-pinned GitHub tarball workspace stager."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

from pr_guardian.agent.errors import PolicyViolationError
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient


class GitHubWorkspaceStager:
    """Downloads and safely extracts a SHA-pinned GitHub repository tarball."""

    def __init__(self, settings: Settings, github: GitHubClient, cache_root: Path | None = None) -> None:
        self._settings = settings
        self._github = github
        self._cache_root = cache_root or (settings.database_path.parent / "workspaces")
        self._cache_root.mkdir(parents=True, exist_ok=True)

    def resolve(self, repo: str, head_sha: str) -> Path:
        """Return local extracted directory for `(repo, head_sha)`, downloading if needed."""
        safe_repo = repo.replace("/", "_")
        safe_sha = "".join(c for c in head_sha if c.isalnum())[:40]
        target_dir = self._cache_root / f"{safe_repo}_{safe_sha}"
        if target_dir.exists() and any(target_dir.iterdir()):
            return target_dir

        resp = self._github._request("GET", f"/repos/{repo}/tarball/{head_sha}")
        target_dir.mkdir(parents=True, exist_ok=True)

        with tarfile.open(fileobj=io.BytesIO(resp.content), mode="r:gz") as tf:
            members = tf.getmembers()
            for member in members:
                if member.issym() or member.islnk():
                    raise PolicyViolationError(f"Symlink rejected in repository tarball: {member.name}")
                parts = Path(member.name).parts
                if len(parts) <= 1:
                    continue
                rel_parts = parts[1:]
                if any(p in {"..", ""} or ":" in p for p in rel_parts):
                    raise PolicyViolationError(f"Unsafe path in repository tarball: {member.name}")
                dest = (target_dir / Path(*rel_parts)).resolve()
                if not str(dest).startswith(str(target_dir.resolve())):
                    raise PolicyViolationError(f"Tarball path escape blocked: {member.name}")
                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    extracted = tf.extractfile(member)
                    if extracted is not None:
                        dest.write_bytes(extracted.read())

        return target_dir
