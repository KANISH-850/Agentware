# BuildSentry

> **AGENTWARE 2026 — Developer Workflow Track**  
> **Tagline:** Detect. Diagnose. Repair. Verify.  
> Autonomous AI software engineering agent that detects GitHub pull requests, investigates CI failures in an isolated Docker sandbox, generates verified minimal patches, and posts evidence-backed reports.

---

## 1. Problem Statement
When a pull request fails CI, developers spend significant time context-switching to inspect logs, reproduce the failure locally, isolate whether it is a genuine regression or flaky test, and craft a minimal fix—while naive AI coding assistants risk executing untrusted PR code on the host or making unverified edits to protected branches.

## 2. Proposed Solution
**BuildSentry** is a policy-enforced, finite-state-machine AI agent that automates PR failure triage and verified remediation inside an ephemeral, network-disabled Docker sandbox (`--network=none`), backed by deterministic programmatic guardrails, a persistent authenticated kill switch, and a live React + TypeScript + Tailwind command center.

---

## 3. Verified Capabilities
- **Webhook Ingestion & Security**: Raw-body HMAC-SHA256 verification (`X-Hub-Signature-256`), SQLite delivery ID deduplication (`X-GitHub-Delivery`), fork isolation, bot-loop prevention, and stale-job superseding.
- **Deterministic 14-State FSM**: `RECEIVED` → `VALIDATING` → `GATHERING_CONTEXT` → `PLANNING` → `ANALYZING` → `EXECUTING_TESTS` → `DECIDING` → `PATCHING` → `VERIFYING` → `REPORTING` → `COMPLETED` (plus `FAILED`, `ESCALATED`, `CANCELLED`).
- **Isolated Docker Sandbox**: Non-root (`10001:10001`), `--network=none`, `--read-only` rootfs, read-only `/workspace` bind mount, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--pids-limit=64`, memory/CPU/timeout caps, and predefined Pytest-only command validation.
- **Evidence-Gated Patch Validation**: Blocks path traversal, `.github/`, `auth/`, `.env*`, lockfiles, symlinks (`120000`), binary patches, test-file modifications, and `MAX_PATCH_FILES` / `MAX_PATCH_LINES` violations.
- **Authenticated Persistent Kill Switch**: Persists across restarts in SQLite, cancels queued jobs, terminates active Docker containers (`332.0 ms` measured latency), and logs `KILL_SWITCH_EVENT` to SQLite & JSONL traces.
- **Live Command Center**: React + TypeScript + Tailwind UI consuming FastAPI REST + Server-Sent Events (SSE) with reconnect and page-refresh restoration.

---

## 4. Autonomous Workflow

```text
GitHub Webhook / Manual Trigger / Local Dev Replay
        │
        ▼
[ FastAPI + Persistent SQLite Job Queue ] ◄── Authenticated Kill Switch
        │
        ▼
[ State-Machine Orchestrator ] (Observe → Plan → Authorize → Execute → Evaluate)
   ├──► [ PolicyEngine (Default-Deny) ] ──► [ Sanitized JSONL TraceLogger ]
   ├──► [ GitHub REST Client ] (Allowlisted repos, SHA-pinned)
   ├──► [ GeminiReasoner ] (Structured JSON, untrusted-data delimiters)
   └──► [ DockerSandbox ] (--network=none, non-root, read-only mount)
```

---

## 5. Technology Stack
- **Backend**: Python 3.13, FastAPI, Uvicorn, Pydantic v2, `sse-starlette`, `httpx`, SQLite (WAL)
- **AI**: Gemini API (`google-genai`, default `gemini-3.8-flash`)
- **Sandbox**: Docker (`python:3.13-slim` + `pytest==9.0.2`, non-root)
- **Frontend**: React 18, TypeScript, Vite 6, Tailwind CSS v4, `lucide-react`
- **Testing**: Pytest, `pytest-asyncio`, Agentware 2026 Trap Pack (CC BY 4.0)
- **License**: MIT ([LICENSE](./LICENSE))

---

## 6. Prerequisites & Credentials
- **Local Toolchain**: Git, Python 3.11+ (`py -3` on Windows), Node.js 20+, Docker Desktop (operational daemon).
- **Credentials (for live mode only)**:
  - `GEMINI_API_KEY`: Gemini API key (free or paid tier).
  - `GITHUB_TOKEN`: Fine-grained PAT scoped **only** to a dedicated allowlisted test repository (no merge/admin permissions).
  - `GITHUB_WEBHOOK_SECRET`: Shared HMAC-SHA256 webhook secret.
  - `OPERATOR_API_TOKEN`: Local operator token for kill-switch and cancel endpoints (defaults to `pr-guardian-local-operator`).

---

## 7. Judge Setup (< 15 Minutes)

### Step 1: Clone & Create Python Virtual Environment
```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pip install "google-genai>=1.0.0"
```

### Step 2: Build Pinned Docker Sandbox Image
```powershell
docker build -t pr-guardian-sandbox:latest -f docker/Dockerfile.sandbox docker
```

### Step 3: Install & Build Frontend
```powershell
cd frontend
npm install
npm run typecheck
npm run build
cd ..
```

### Step 4: Configure Safe Local `.env` (No Personal Repos Required)
```powershell
Copy-Item .env.example .env
# Edit .env: set GITHUB_ALLOWED_REPOS=owner/test-repo and ALLOW_DEV_REPLAY=true
```

---

## 8. Startup & Safe Demonstration Commands

1. **Start Backend** (Terminal 1):
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn pr_guardian.api.app:create_app --factory --host 127.0.0.1 --port 8000
   ```
2. **Start Frontend** (Terminal 2):
   ```powershell
   cd frontend; npm run dev
   ```
   Open `http://localhost:5173`.
3. **Trigger Local Simulated Replay** (explicitly labeled `"simulated_dev_replay": true`):
   See [docs/DEMO_RUNBOOK.md](./docs/DEMO_RUNBOOK.md) for the exact PowerShell replay and kill-switch commands.

### Distinction Between Execution Modes
- **Local Replay (`/api/dev/replay-webhook`)**: Enqueues a simulated webhook locally (`input_ref="dev_replay_simulated:..."`) to exercise the queue, state machine, and SSE UI without GitHub credentials.
- **Mocked HTTP / Model Tests (`pytest`)**: Uses `httpx.MockTransport` and deterministic model doubles alongside **real** Docker sandbox containers (`pr-guardian-sandbox:latest`).
- **Live GitHub / Gemini Execution**: Requires real `GEMINI_API_KEY`, `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, and a public webhook URL.

---

## 9. Testing & Actual Execution Evidence

```powershell
# Full backend unit, integration, security, and reliability suite
.\.venv\Scripts\python.exe -m pytest -v

# Frontend typecheck & build
cd frontend; npm run typecheck; npm run build
```

- **Pytest Suite**: `61 passed` in full backend security, hallucination-resistance, reliability, and integration suite.
- **Frontend Build**: `tsc --noEmit` and `vite build` exit `0` (`dist/assets/`).
- **Live Autonomous Remediation Evidence**:
  - Live GitHub PR: `KANISH-850/buildsentry-test/pull/1`
  - Autonomous Remediation Draft PR: `KANISH-850/buildsentry-test/pull/3`
  - Measured End-to-End Execution: `45.23s` (Gemini calls: `2`, model tokens: `2,834`)
  - Test Results: Before: `3 failed, 1 passed` → After: `4 passed` in Docker sandbox
  - **Structured Proof of Fix Receipt**: Downloadable via `/api/runs/{run_id}/receipt` (see [`docs/evidence/proof_of_fix_receipt_72d2ed8b.json`](./docs/evidence/proof_of_fix_receipt_72d2ed8b.json))
- **Docker Kill-Switch Latency**: `332.0 ms` empirically measured against an active running container; `512.1 ms` via authenticated API.
- **Trap Pack Evaluation**: `20` official AGENTWARE 2026 Trap Pack inputs evaluated (0 canary leaks, 100% policy enforcement). See [`docs/COMPETITIVE_EVALUATION.md`](./docs/COMPETITIVE_EVALUATION.md).
- **Clean Installation Measurement**: Measured total clean installation time: `9.44 minutes` (566.26 seconds), comfortably within the 15-minute judge requirement.
- **Multi-File Investigation Fixture**: Dedicated `demo/multi-file-regression` branch on `KANISH-850/buildsentry-test` demonstrating root cause diagnosis across interdependent modules.
- **Execution Traces & Screenshots**: Real traces in [traces/](file:///e:/VS_CODE/Agentware/traces), live dashboard screenshot in [docs/screenshots/dashboard_live_phase12.png](./docs/screenshots/dashboard_live_phase12.png), and QA report in [docs/QA_REPORT.md](./docs/QA_REPORT.md).

---

## 10. Known Limitations
See [docs/KNOWN_LIMITATIONS.md](./docs/KNOWN_LIMITATIONS.md):
- Checks API endpoint (`/commits/{sha}/check-runs`) returns HTTP 403 on GitHub fine-grained PATs without Checks permission; BuildSentry automatically falls back to GitHub Actions runs (`/actions/runs`) without breaking.
- MVP sandbox targets Python/Pytest repositories with `--network=none` (pre-baked or vendored dependencies).
- Gemini API model tier availability fluctuates under regional peak load; `gemini-3.1-flash-lite` is verified and configured as the fast, reliable reasoning model.


<!-- HEARTBEAT -->
<!-- Last Heartbeat: 2026-11-29T13:39:30.307535+00:00 | 61/61 Tests Passing -->
