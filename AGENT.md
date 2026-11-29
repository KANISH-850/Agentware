# AGENT.md — BuildSentry Specification

**Track:** Developer Workflow  
**Project:** BuildSentry  
**Tagline:** Detect. Diagnose. Repair. Verify.  
**License:** MIT  

---

## 1. Agent Objectives
BuildSentry autonomously detects pull request events and CI failures on allowlisted GitHub repositories, reproduces test failures inside an isolated Docker sandbox, diagnoses root causes, generates and verifies minimal source patches, and reports evidence-backed outcomes without human intervention during the run.

---

## 2. System Architecture & Execution Loop
Control loop: **Observe → Plan → Authorize → Execute → Evaluate → Continue, Retry, Escalate, or Stop.**

- **Control Plane**: FastAPI (`api/app.py`), `Orchestrator` (`agent/orchestrator.py`), `JobQueue` (`storage/queue.py`), `Database` (`storage/database.py`), `PolicyEngine` (`safety/policy.py`), `CancellationController` (`agent/cancellation.py`).
- **Reasoning Plane**: `GeminiReasoner` (`agent/gemini_reasoner.py`) using `google-genai` (default model: `gemini-3.8-flash`, configurable via `GEMINI_MODEL`) with strict Pydantic JSON schema validation and `<<<UNTRUSTED_DATA>>>` delimiters. Hidden chain-of-thought is never requested or stored.
- **Execution Plane**: `DockerSandbox` (`sandbox/runner.py`) running `pr-guardian-sandbox:latest` (`python:3.13-slim` + `pytest==9.0.2`).

---

## 3. State Transitions

| State | Purpose | Allowed Next States |
|---|---|---|
| `RECEIVED` | Run created | `VALIDATING`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `VALIDATING` | Check allowlist & policy | `GATHERING_CONTEXT`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `GATHERING_CONTEXT` | Fetch PR diff & CI logs | `PLANNING`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `PLANNING` | Select next action | `ANALYZING`, `EXECUTING_TESTS`, `PATCHING`, `REPORTING`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `ANALYZING` | Diagnose root cause | `PLANNING`, `EXECUTING_TESTS`, `DECIDING`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `EXECUTING_TESTS` | Run baseline tests in Docker | `DECIDING`, `ANALYZING`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `DECIDING` | Evaluate evidence | `PLANNING`, `ANALYZING`, `PATCHING`, `REPORTING`, `COMPLETED`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `PATCHING` | Generate & validate patch | `VERIFYING`, `DECIDING`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `VERIFYING` | Verify patch in Docker | `DECIDING`, `REPORTING`, `PATCHING`, `COMPLETED`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `REPORTING` | Post evidence-backed report | `COMPLETED`, `FAILED`, `ESCALATED`, `CANCELLED` |
| `COMPLETED` / `FAILED` / `ESCALATED` / `CANCELLED` | Terminal states | *(none)* |

---

## 4. Tool Contracts & Permission Boundaries
Every tool in `ToolRegistry` (`agent/tools.py`) has typed Pydantic input/output models and must pass `PolicyEngine.authorize_tool_call()` (default-deny per `RunState`):
- **Read Tools (`GATHERING_CONTEXT`)**: `fetch_repo_metadata`, `fetch_pr_metadata`, `fetch_pr_files`, `fetch_repo_file`, `fetch_ci_status`, `fetch_ci_logs`, `fetch_agent_comments`, `fetch_pr_context`.
- **Execution (`EXECUTING_TESTS`, `VERIFYING`)**: `run_sandbox_tests` (predefined Pytest commands only; requires `is_sandboxed=True` and `SANDBOX_NETWORK_DISABLED=true`).
- **AI (`ANALYZING`, `PATCHING`)**: `analyze_failure`, `propose_patch` (bounded by `MAX_MODEL_CALLS` and `MAX_MODEL_TOKENS`).
- **Write Tools (`PATCHING`, `REPORTING`)**: `post_pr_comment`, `create_fix_branch` (blocked unless `ALLOW_GITHUB_WRITE_ACTIONS=true` and `validate_branch_writable()` passes).
- **Permanently Blocked**: `merge_pr`, `auto_merge`, `force_push`, `delete_branch`, `shell_exec`, `host_exec`.

---

## 5. Completion, Retry & Escalation Conditions
- **Completion (`COMPLETED`)**: Baseline tests pass (`exit_code == 0`), or a policy-validated candidate patch passes verification in Docker (`exit_code == 0`) and reporting completes.
- **Bounded Retries**: Transient tool/API errors retry up to `MAX_STEP_RETRIES` (default `2`); failing candidate patches retry up to `MAX_PATCH_RETRIES` (default `2`), discarding failed candidates and preserving audit evidence.
- **Escalation (`ESCALATED`)**: Policy violation, unsupported non-Python repository, retry/step/duration/model budget exhaustion, or source PR `head_sha` change before publication.
- **Cancellation (`CANCELLED`)**: Per-run `CancellationToken` or global persistent kill switch (`332.0 ms` measured Docker kill latency).

---

## 6. Actual Limitations
- Python/Pytest MVP sandbox only; non-Python repos escalate as `UNSUPPORTED`.
- Live Gemini/GitHub execution requires user-supplied `.env` credentials (`test_live_gemini_structured_plan` skipped when `GEMINI_API_KEY` is unset).
- See [docs/KNOWN_LIMITATIONS.md](./docs/KNOWN_LIMITATIONS.md) for full details.
