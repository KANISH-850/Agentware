"""Typed tool registry with strict input/output schemas and policy enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Generic, TypeVar

from pydantic import BaseModel, Field

from pr_guardian.agent.errors import PolicyViolationError
from pr_guardian.agent.states import RunState
from pr_guardian.config import Settings
from pr_guardian.safety.policy import PolicyDecision, PolicyEngine
from pr_guardian.safety.redaction import redact_structure

InputT = TypeVar("InputT", bound=BaseModel)
OutputT = TypeVar("OutputT", bound=BaseModel)


# --- Structured Tool Input / Output Schemas ---


class FetchPRContextInput(BaseModel):
    repo: str = Field(min_length=3)
    pr_number: int = Field(ge=1)
    head_sha: str = Field(min_length=7)


class FetchPRContextOutput(BaseModel):
    title: str
    body_untrusted: str
    diff_untrusted: str
    changed_files: list[str]


class FetchCILogsInput(BaseModel):
    repo: str = Field(min_length=3)
    head_sha: str = Field(min_length=7)


class FetchCILogsOutput(BaseModel):
    failed_checks: list[str]
    logs_untrusted: str


class AnalyzeFailureInput(BaseModel):
    repo: str
    pr_number: int
    diff_untrusted: str
    logs_untrusted: str
    test_output_untrusted: str = ""


class AnalyzeFailureOutput(BaseModel):
    root_cause_summary: str
    suspected_files: list[str]
    needs_patch: bool
    tokens_used: int = 0


class RunSandboxTestsInput(BaseModel):
    repo: str
    head_sha: str
    test_command: list[str] = Field(default_factory=lambda: ["pytest", "-q"])
    patch_diff: str | None = None


class RunSandboxTestsOutput(BaseModel):
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    sandboxed: bool = True


class ProposePatchInput(BaseModel):
    repo: str
    root_cause_summary: str
    suspected_files: list[str]
    diff_untrusted: str
    test_output_untrusted: str


class ProposePatchOutput(BaseModel):
    patch_diff: str
    rationale: str
    tokens_used: int = 0


class PostPRCommentInput(BaseModel):
    repo: str
    pr_number: int
    target_branch: str
    body: str


class PostPRCommentOutput(BaseModel):
    posted: bool
    comment_url: str | None = None


@dataclass(frozen=True)
class RegisteredTool(Generic[InputT, OutputT]):
    """Metadata and handler for a single typed tool."""

    name: str
    input_model: type[InputT]
    output_model: type[OutputT]
    handler: Callable[[InputT], OutputT]
    is_external_write: bool = False
    is_sandboxed: bool = True
    uses_model: bool = False


@dataclass(frozen=True)
class ToolExecutionResult:
    """Result returned by ToolRegistry.execute with policy & sanitization details."""

    tool_name: str
    policy_decision: PolicyDecision
    sanitized_params: dict[str, Any]
    output: BaseModel | None
    sanitized_output: dict[str, Any] | None


class ToolRegistry:
    """Default-deny registry ensuring every tool call is typed and policy-authorized."""

    def __init__(self, settings: Settings, policy: PolicyEngine) -> None:
        self._settings = settings
        self._policy = policy
        self._tools: dict[str, RegisteredTool[Any, Any]] = {}

    def register(self, tool: RegisteredTool[Any, Any]) -> None:
        self._tools[tool.name] = tool

    def is_registered(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> list[str]:
        return sorted(self._tools.keys())

    def execute(
        self,
        *,
        state: RunState,
        tool_name: str,
        raw_params: dict[str, Any],
    ) -> ToolExecutionResult:
        secrets = self._settings.configured_secrets()
        sanitized_params = redact_structure(raw_params, secrets)

        tool = self._tools.get(tool_name)
        if tool is None:
            decision = self._policy.authorize_tool_call(
                state=state,
                tool_name=tool_name,
                params=raw_params,
                is_registered=False,
            )
            raise PolicyViolationError(f"{decision.rule_id}: {decision.reason}")

        validated_input = tool.input_model.model_validate(raw_params)
        decision = self._policy.authorize_tool_call(
            state=state,
            tool_name=tool_name,
            params=validated_input.model_dump(),
            is_registered=True,
            is_external_write=tool.is_external_write,
            is_sandboxed=tool.is_sandboxed,
        )
        if not decision.allowed:
            raise PolicyViolationError(f"{decision.rule_id}: {decision.reason}")

        raw_output = tool.handler(validated_input)
        validated_output = tool.output_model.model_validate(raw_output)
        sanitized_output = redact_structure(validated_output.model_dump(), secrets)

        return ToolExecutionResult(
            tool_name=tool_name,
            policy_decision=decision,
            sanitized_params=sanitized_params,
            output=validated_output,
            sanitized_output=sanitized_output,
        )
