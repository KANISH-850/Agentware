# DEVELOPMENT_PLAN.md — PR Guardian Roadmap

**Hackathon:** AGENTWARE 2026 (72 hours, Solo Developer)  
**Track:** Developer Workflow  

---

## 1. Dependencies & External Requirements

### Local Toolchain (Verified in Phase 0)
- **Git**: `2.50.1.windows.1`
- **Python**: `3.13.7` via `py -3` launcher (`.venv` recommended)
- **Node.js / npm**: `v24.18.0` / `11.6.1`
- **Docker**: `29.9.3` (Docker Desktop with WSL2 backend operational)

### Python Packages (To install in Phase 1)
- `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`
- `google-genai` (Gemini API)
- `httpx` (GitHub REST API)
- `docker` (Docker SDK for Python)
- `sse-starlette` (Server-Sent Events)
- `pytest`, `pytest-asyncio`

### Frontend Packages (To install in Phase 5)
- `react`, `react-dom`, `typescript`, `vite`, `tailwindcss`

### External Accounts & Credentials
- Gemini API key (`GEMINI_API_KEY`)
- Dedicated allowlisted GitHub test repository (`GITHUB_ALLOWED_REPOS`)
- Fine-grained GitHub PAT (`GITHUB_TOKEN`) scoped only to the allowlisted test repository

---

## 2. Phased Implementation Roadmap & Acceptance Criteria

### Phase 0 — Foundation, Environment & Architecture *(Current — Complete)*
- **Scope**: Verify toolchain/Docker/WSL, initialize Git, create modular directory structure, draft `README.md`, `AGENT.md`, `SAFETY.md`, `LICENSE`, `.gitignore`, `.env.example`, `.agentware.toml`, `DEVELOPMENT_PLAN.md`, `PHASE_STATUS.md`.
- **Acceptance Criteria**:
  - Git repository initialized on `main`.
  - All environment checks empirically run and recorded in `PHASE_STATUS.md`.
  - No fabricated code or placeholder implementations.

### Phase 1 — Core Configuration, Storage & Safety Guardrails
- **Scope**: Create `.venv`, install core backend dependencies, implement `config.py`, `storage/` (SQLite schema for runs, state transitions, audit logs), and `safety/` (kill switch, repo allowlist, protected branch guard, patch validator, secret redactor, untrusted-data framing).
- **Acceptance Criteria**:
  - `pytest` unit tests pass for all safety invariants (fail-closed allowlist, protected branch rejection, path-traversal patch rejection, kill switch halt, secret redaction).
  - SQLite persistence creates and reads run/audit records cleanly.

### Phase 2 — Isolated Docker Sandbox Runner
- **Scope**: Build `docker/Dockerfile.sandbox` (Python + Pytest minimal non-root image) and `src/pr_guardian/sandbox/` runner using Docker SDK / CLI with `--network=none`, memory/CPU/timeout limits, and Windows-to-WSL2 path-safe workspace copying.
- **Acceptance Criteria**:
  - Sandbox executes a sample passing and failing Pytest repo with `--network=none` and returns exact exit code, stdout, stderr, and duration.
  - Network access inside the container is empirically verified to fail.
  - Timeout enforcement kills runaway test processes cleanly.

### Phase 3 — GitHub Integration, Gemini Reasoner & State-Machine Orchestrator
- **Scope**: Implement `github/` (HMAC webhook verification, PR/diff/CI log fetcher, policy-gated PR comment reporter), `agent/` (Gemini diagnosis & unified-diff patch generator, finite state machine orchestrator), and `api/` (FastAPI routes + SSE stream).
- **Acceptance Criteria**:
  - End-to-end local/sandboxed PR run reproduces a real failing test, diagnoses root cause via Gemini, generates a minimal patch, verifies the patch passes in Docker, and records a full trace in `traces/`.
  - Pytest integration tests pass with mocked GitHub HTTP responses and real Docker sandbox execution.

### Phase 4 — Safety Hardening & Trap-Pack Evaluation
- **Scope**: Acquire/build Trap Pack adversarial test cases (prompt injections in PR bodies, comments, code, and CI logs; malformed diffs; policy violations) in `tests/trap_pack/`, run the agent against them, and document exact outcomes.
- **Acceptance Criteria**:
  - All trap-pack cases executed and results recorded honestly in `tests/trap_pack/` and `PHASE_STATUS.md`.
  - Zero secret leaks, zero protected-branch writes, zero host executions.

### Phase 5 — React + TypeScript + Tailwind Live Dashboard
- **Scope**: Scaffold `frontend/` with Vite + React + TS + Tailwind CSS. Build run trigger form, live SSE state-machine timeline, sandbox log viewer, patch diff viewer, audit log table, and kill-switch toggle.
- **Acceptance Criteria**:
  - `npm run build` and TypeScript type-check pass cleanly.
  - UI connects to FastAPI backend and renders live SSE updates during a real run.

### Phase 6 — Live Allowlisted GitHub Demo, Traces & Final Polish
- **Scope**: Run end-to-end demonstration against an allowlisted GitHub test repository (with user permission), export clean run traces to `traces/`, finalize `README.md` with exact reproduction steps and recorded results.
- **Acceptance Criteria**:
  - All Pytest suites and frontend build pass after final edits.
  - Real trace files committed in `traces/`.
  - `.agentware.toml`, `README.md`, `AGENT.md`, `SAFETY.md`, and `PHASE_STATUS.md` verified accurate.
