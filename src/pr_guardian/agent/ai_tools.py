"""Tool registrations for GeminiReasoner and DockerSandbox."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from pr_guardian.agent.gemini_reasoner import GeminiReasoner
from pr_guardian.agent.tools import (
    AnalyzeFailureInput,
    AnalyzeFailureOutput,
    ProposePatchInput,
    ProposePatchOutput,
    RegisteredTool,
    RunSandboxTestsInput,
    RunSandboxTestsOutput,
    ToolRegistry,
)
from pr_guardian.sandbox.runner import DockerSandbox


def register_intelligence_and_sandbox_tools(
    registry: ToolRegistry,
    reasoner: GeminiReasoner,
    sandbox: DockerSandbox,
    workspace_resolver: Callable[[str, str], Path] | None = None,
    token_lookup: Callable[[str, str], object | None] | None = None,
) -> None:
    """Register Gemini AI tools and Docker sandbox execution tool into `registry`."""

    def _run_sandbox(inp: RunSandboxTestsInput) -> RunSandboxTestsOutput:
        repo_dir = (
            workspace_resolver(inp.repo, inp.head_sha)
            if workspace_resolver is not None
            else Path.cwd()
        )
        token = token_lookup(inp.repo, inp.head_sha) if token_lookup is not None else None
        res = sandbox.run_tests(
            repo_dir=repo_dir,
            command=inp.test_command,
            patch_diff=inp.patch_diff,
            cancellation_token=token,  # type: ignore[arg-type]
        )
        if not res.supported:
            from pr_guardian.agent.errors import PolicyViolationError

            raise PolicyViolationError(res.stderr or "Unsupported repository language/framework")
        return RunSandboxTestsOutput(
            exit_code=res.exit_code,
            stdout=res.stdout,
            stderr=res.stderr,
            duration_ms=res.duration_ms,
            timed_out=res.timed_out,
            sandboxed=True,
        )

    def _analyze_failure(inp: AnalyzeFailureInput) -> AnalyzeFailureOutput:
        _, out = reasoner.analyze_failure(
            repo=inp.repo,
            pr_number=inp.pr_number,
            diff_text=inp.diff_untrusted,
            ci_logs=inp.logs_untrusted,
            test_output=inp.test_output_untrusted,
        )
        return out

    def _propose_patch(inp: ProposePatchInput) -> ProposePatchOutput:
        return reasoner.propose_patch(
            repo=inp.repo,
            root_cause_summary=inp.root_cause_summary,
            suspected_files=inp.suspected_files,
            diff_text=inp.diff_untrusted,
            test_output=inp.test_output_untrusted,
        )

    registry.register(
        RegisteredTool(
            "run_sandbox_tests",
            RunSandboxTestsInput,
            RunSandboxTestsOutput,
            _run_sandbox,
            is_sandboxed=True,
        )
    )
    registry.register(
        RegisteredTool(
            "analyze_failure",
            AnalyzeFailureInput,
            AnalyzeFailureOutput,
            _analyze_failure,
            uses_model=True,
        )
    )
    registry.register(
        RegisteredTool(
            "propose_patch",
            ProposePatchInput,
            ProposePatchOutput,
            _propose_patch,
            uses_model=True,
        )
    )
