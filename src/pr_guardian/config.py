"""Application configuration management for PR Guardian."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Typed, validated configuration loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Gemini API ---
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.1-flash-lite", alias="GEMINI_MODEL")

    # --- GitHub Integration ---
    github_api_base_url: str = Field(default="https://api.github.com", alias="GITHUB_API_BASE_URL")
    github_api_timeout_seconds: float = Field(default=15.0, gt=0.5, le=120.0, alias="GITHUB_API_TIMEOUT_SECONDS")
    github_token: str = Field(default="", alias="GITHUB_TOKEN")
    github_webhook_secret: str = Field(default="", alias="GITHUB_WEBHOOK_SECRET")
    github_allowed_repos: Annotated[list[str], NoDecode] = Field(default_factory=list, alias="GITHUB_ALLOWED_REPOS")
    github_allow_fork_prs: bool = Field(default=False, alias="GITHUB_ALLOW_FORK_PRS")
    github_bot_login: str = Field(default="pr-guardian[bot]", alias="GITHUB_BOT_LOGIN")
    github_comment_marker: str = Field(default="<!-- pr-guardian-report -->", alias="GITHUB_COMMENT_MARKER")
    allow_dev_replay: bool = Field(default=True, alias="ALLOW_DEV_REPLAY")
    worker_poll_interval_seconds: float = Field(default=0.2, gt=0.01, le=30.0, alias="WORKER_POLL_INTERVAL_SECONDS")
    protected_branches: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["main", "master", "production", "release"],
        alias="PROTECTED_BRANCHES",
    )
    branch_allowed_prefixes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["pr-guardian/", "fix/", "feature/", "feat/"],
        alias="BRANCH_ALLOWED_PREFIXES",
    )

    # --- Safety & Policy Controls ---
    kill_switch: bool = Field(default=False, alias="PR_GUARDIAN_KILL_SWITCH")
    operator_api_token: str = Field(default="pr-guardian-local-operator", alias="OPERATOR_API_TOKEN")
    allow_github_write_actions: bool = Field(default=False, alias="ALLOW_GITHUB_WRITE_ACTIONS")
    allow_autonomous_remediation: bool = Field(default=False, alias="ALLOW_AUTONOMOUS_REMEDIATION")
    remediation_allowed_repos: Annotated[list[str], NoDecode] = Field(default_factory=list, alias="REMEDIATION_ALLOWED_REPOS")
    allow_dependency_lockfile_edits: bool = Field(default=False, alias="ALLOW_DEPENDENCY_LOCKFILE_EDITS")
    max_patch_files: int = Field(default=3, ge=1, le=20, alias="MAX_PATCH_FILES")
    max_patch_lines: int = Field(default=80, ge=1, le=1000, alias="MAX_PATCH_LINES")

    # --- Execution Bounds & Model Limits ---
    max_agent_steps: int = Field(default=20, ge=1, le=200, alias="MAX_AGENT_STEPS")
    max_patch_retries: int = Field(default=2, ge=0, le=10, alias="MAX_PATCH_RETRIES")
    max_step_retries: int = Field(default=2, ge=0, le=5, alias="MAX_STEP_RETRIES")
    max_run_duration_seconds: float = Field(default=300.0, gt=1.0, le=3600.0, alias="MAX_RUN_DURATION_SECONDS")
    max_model_calls: int = Field(default=10, ge=1, le=100, alias="MAX_MODEL_CALLS")
    max_model_tokens: int = Field(default=100_000, ge=1000, le=2_000_000, alias="MAX_MODEL_TOKENS")

    # --- Input Size Limits ---
    max_input_bytes: int = Field(default=512_000, ge=1024, alias="MAX_INPUT_BYTES")
    max_diff_bytes: int = Field(default=256_000, ge=1024, alias="MAX_DIFF_BYTES")
    max_log_bytes: int = Field(default=256_000, ge=1024, alias="MAX_LOG_BYTES")

    # --- Docker Sandbox ---
    sandbox_image: str = Field(default="pr-guardian-sandbox:latest", alias="SANDBOX_IMAGE")
    sandbox_timeout_seconds: int = Field(default=120, ge=5, le=600, alias="SANDBOX_TIMEOUT_SECONDS")
    sandbox_memory_limit: str = Field(default="512m", alias="SANDBOX_MEMORY_LIMIT")
    sandbox_cpu_quota: int = Field(default=100_000, ge=10_000, alias="SANDBOX_CPU_QUOTA")
    sandbox_network_disabled: bool = Field(default=True, alias="SANDBOX_NETWORK_DISABLED")

    # --- Server & Storage ---
    app_host: str = Field(default="127.0.0.1", alias="APP_HOST")
    app_port: int = Field(default=8000, ge=1, le=65535, alias="APP_PORT")
    database_path: Path = Field(default=Path("data/pr_guardian.db"), alias="DATABASE_PATH")
    traces_dir: Path = Field(default=Path("traces"), alias="TRACES_DIR")
    frontend_origin: str = Field(default="http://localhost:5173", alias="FRONTEND_ORIGIN")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    @field_validator(
        "github_allowed_repos",
        "remediation_allowed_repos",
        "protected_branches",
        "branch_allowed_prefixes",
        mode="before",
    )
    @classmethod
    def _parse_comma_list(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("Expected comma-separated string or list of strings")

    def configured_secrets(self) -> list[str]:
        """Return non-empty secret values for redaction (never log this list)."""
        return [s for s in (self.gemini_api_key, self.github_token, self.github_webhook_secret) if s]
