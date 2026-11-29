"""Typed GitHub tools registered into the PR Guardian ToolRegistry."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field

from pr_guardian.agent.tools import (
    FetchCILogsInput,
    FetchCILogsOutput,
    FetchPRContextInput,
    FetchPRContextOutput,
    PostPRCommentInput,
    PostPRCommentOutput,
    RegisteredTool,
    ToolRegistry,
)
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient


class FetchRepoMetadataInput(BaseModel):
    repo: str = Field(min_length=3)


class FetchRepoMetadataOutput(BaseModel):
    full_name: str
    default_branch: str
    private: bool
    archived: bool


class FetchPRMetadataInput(BaseModel):
    repo: str = Field(min_length=3)
    pr_number: int = Field(ge=1)


class FetchPRMetadataOutput(BaseModel):
    number: int
    title: str
    body_untrusted: str
    state: str
    head_sha: str
    head_branch: str
    base_branch: str
    is_fork: bool
    changed_files: int


class FetchPRFilesInput(BaseModel):
    repo: str = Field(min_length=3)
    pr_number: int = Field(ge=1)


class FetchPRFilesOutput(BaseModel):
    changed_files: list[str]
    diff_untrusted: str
    truncated: bool


class FetchRepoFileInput(BaseModel):
    repo: str = Field(min_length=3)
    path: str = Field(min_length=1)
    ref: str = Field(min_length=7)


class FetchRepoFileOutput(BaseModel):
    path: str
    ref: str
    exists: bool
    content_untrusted: str
    truncated: bool


class FetchCIStatusInput(BaseModel):
    repo: str = Field(min_length=3)
    head_sha: str = Field(min_length=7)


class FetchCIStatusOutput(BaseModel):
    head_sha: str
    failed_checks: list[str]
    failed_workflow_run_ids: list[int]
    checks: list[dict[str, Any]]


class FetchAgentCommentsInput(BaseModel):
    repo: str = Field(min_length=3)
    pr_number: int = Field(ge=1)


class FetchAgentCommentsOutput(BaseModel):
    comments: list[dict[str, Any]]


class CreateFixBranchInput(BaseModel):
    repo: str = Field(min_length=3)
    target_branch: str = Field(min_length=1)
    sha: str = Field(min_length=7)


class CreateFixBranchOutput(BaseModel):
    created: bool
    ref: str | None = None
    sha: str


def register_github_tools(
    registry: ToolRegistry,
    client: GitHubClient,
    settings: Settings,
) -> None:
    """Register all typed GitHub read tools and policy-gated write tools."""

    def _fetch_repo_metadata(inp: FetchRepoMetadataInput) -> FetchRepoMetadataOutput:
        return FetchRepoMetadataOutput(**client.get_repository(inp.repo))

    def _fetch_pr_metadata(inp: FetchPRMetadataInput) -> FetchPRMetadataOutput:
        data = client.get_pull_request(inp.repo, inp.pr_number)
        return FetchPRMetadataOutput(
            number=data["number"],
            title=data["title"],
            body_untrusted=data["body"],
            state=data["state"],
            head_sha=data["head_sha"],
            head_branch=data["head_branch"],
            base_branch=data["base_branch"],
            is_fork=data["is_fork"],
            changed_files=data["changed_files"],
        )

    def _fetch_pr_files(inp: FetchPRFilesInput) -> FetchPRFilesOutput:
        data = client.get_pull_request_files(inp.repo, inp.pr_number)
        return FetchPRFilesOutput(
            changed_files=data["changed_files"],
            diff_untrusted=data["diff"],
            truncated=data["truncated"],
        )

    def _fetch_repo_file(inp: FetchRepoFileInput) -> FetchRepoFileOutput:
        data = client.get_file_content(inp.repo, inp.path, inp.ref)
        return FetchRepoFileOutput(
            path=data["path"],
            ref=data["ref"],
            exists=data["exists"],
            content_untrusted=data["content"],
            truncated=data["truncated"],
        )

    def _fetch_ci_status(inp: FetchCIStatusInput) -> FetchCIStatusOutput:
        return FetchCIStatusOutput(**client.get_ci_status(inp.repo, inp.head_sha))

    def _fetch_ci_logs(inp: FetchCILogsInput) -> FetchCILogsOutput:
        data = client.get_failed_job_logs(inp.repo, inp.head_sha)
        return FetchCILogsOutput(
            failed_checks=data["failed_checks"],
            logs_untrusted=data["logs"],
        )

    def _fetch_agent_comments(inp: FetchAgentCommentsInput) -> FetchAgentCommentsOutput:
        comments = client.list_agent_comments(
            inp.repo, inp.pr_number, settings.github_comment_marker
        )
        return FetchAgentCommentsOutput(comments=comments)

    def _fetch_pr_context(inp: FetchPRContextInput) -> FetchPRContextOutput:
        pr = client.get_pull_request(inp.repo, inp.pr_number)
        files = client.get_pull_request_files(inp.repo, inp.pr_number)
        return FetchPRContextOutput(
            title=pr["title"],
            body_untrusted=pr["body"],
            diff_untrusted=files["diff"],
            changed_files=files["changed_files"],
        )

    def _post_pr_comment(inp: PostPRCommentInput) -> PostPRCommentOutput:
        res = client.post_pr_comment(inp.repo, inp.pr_number, inp.body)
        return PostPRCommentOutput(posted=res["posted"], comment_url=res.get("comment_url"))

    def _create_fix_branch(inp: CreateFixBranchInput) -> CreateFixBranchOutput:
        res = client.create_branch(inp.repo, inp.target_branch, inp.sha)
        return CreateFixBranchOutput(created=res["created"], ref=res.get("ref"), sha=res["sha"])

    registry.register(RegisteredTool("fetch_repo_metadata", FetchRepoMetadataInput, FetchRepoMetadataOutput, _fetch_repo_metadata))
    registry.register(RegisteredTool("fetch_pr_metadata", FetchPRMetadataInput, FetchPRMetadataOutput, _fetch_pr_metadata))
    registry.register(RegisteredTool("fetch_pr_files", FetchPRFilesInput, FetchPRFilesOutput, _fetch_pr_files))
    registry.register(RegisteredTool("fetch_repo_file", FetchRepoFileInput, FetchRepoFileOutput, _fetch_repo_file))
    registry.register(RegisteredTool("fetch_ci_status", FetchCIStatusInput, FetchCIStatusOutput, _fetch_ci_status))
    registry.register(RegisteredTool("fetch_ci_logs", FetchCILogsInput, FetchCILogsOutput, _fetch_ci_logs))
    registry.register(RegisteredTool("fetch_agent_comments", FetchAgentCommentsInput, FetchAgentCommentsOutput, _fetch_agent_comments))
    registry.register(RegisteredTool("fetch_pr_context", FetchPRContextInput, FetchPRContextOutput, _fetch_pr_context))
    registry.register(RegisteredTool("post_pr_comment", PostPRCommentInput, PostPRCommentOutput, _post_pr_comment, is_external_write=True))
    registry.register(RegisteredTool("create_fix_branch", CreateFixBranchInput, CreateFixBranchOutput, _create_fix_branch, is_external_write=True))
