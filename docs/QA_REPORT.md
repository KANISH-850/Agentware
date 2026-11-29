# PR Guardian — Independent QA Audit Report

**Audit Date:** 2026-11-28  
**Role:** Independent Senior QA Engineer  
**Scope:** Full-stack backend, state machine, Docker sandbox, GitHub/Gemini integrations, React dashboard, safety guardrails, and Trap Pack evaluation.

---

## 1. Feature Audit Matrix (Part A)

| Feature | Classification | Supporting Evidence & Notes |
|---|---|---|
| **FastAPI Backend** | `VERIFIED_WORKING` | `src/pr_guardian/api/app.py` — `/health`, `/api/overview`, `/api/safety`, `/api/runs`, `/api/runs/{id}`, `/api/runs/{id}/events`, `/api/runs/{id}/trace/export`, `/api/runs/{id}/cancel`, `/api/kill-switch`, `/webhooks/github`, `/api/dev/replay-webhook` all tested via `TestClient` (`44 passed`). |
| **Database (SQLite)** | `VERIFIED_WORKING` | `src/pr_guardian/storage/database.py` — WAL mode, `runs`, `state_transitions`, `audit_events`, `jobs`, `webhook_deliveries`, `system_settings`; startup recovery verified. |
| **GitHub Webhooks** | `VERIFIED_WORKING` | `src/pr_guardian/github/webhook.py` — Raw-body HMAC-SHA256 verification, delivery ID deduplication, fork blocking, bot-loop prevention, stale-job superseding verified in `tests/test_github_integration.py`. *(Live GitHub.com delivery blocked by missing public tunnel/credentials).* |
| **Agent Orchestration** | `VERIFIED_WORKING` | `src/pr_guardian/agent/orchestrator.py` — 14-state FSM, `Observe -> Plan -> Authorize -> Execute -> Evaluate`, step/duration/model/retry bounds verified. |
| **Gemini Integration** | `BLOCKED_BY_EXTERNAL_DEPENDENCY` | `src/pr_guardian/agent/gemini_reasoner.py` — Structured JSON validation & error handling verified with deterministic test doubles; live `google-genai` call (`test_live_gemini_structured_plan`) **SKIPPED** because `GEMINI_API_KEY` is not set. |
| **Repository Context Retrieval** | `PARTIALLY_WORKING` | `GitHubClient` (`src/pr_guardian/github/client.py`) verified against `httpx.MockTransport`; live GitHub.com API blocked by missing `GITHUB_TOKEN`. Additionally, `build_container()` passes `workspace_resolver=None` to `DockerSandbox`, defaulting to `Path.cwd()` unless a repo snapshot fetcher is wired. |
| **Docker Sandbox** | `VERIFIED_WORKING` | `src/pr_guardian/sandbox/runner.py` & `docker/Dockerfile.sandbox` (`pr-guardian-sandbox:latest`) — Non-root (`10001:10001`), `--network=none` empirically verified (`socket.create_connection` fails), `--read-only`, read-only `/workspace` bind mount, timeout kill (`exit_code=124`), zero leftover containers (`docker ps -a`). |
| **Code Review & Findings** | `VERIFIED_WORKING` | `src/pr_guardian/agent/findings.py` — `FindingClassification` & `format_pr_review_comment()` verified in `tests/test_sandbox_and_ai.py`. |
| **CI Failure Diagnosis** | `VERIFIED_WORKING` | Missing/expired CI logs handled gracefully; sandbox reproduction drives diagnosis in `tests/test_sandbox_and_ai.py`. |
| **Root Cause Investigation** | `VERIFIED_WORKING` | End-to-end arithmetic, boundary, and input-handling regressions diagnosed and fixed in `tests/test_remediation.py` using real Docker containers + deterministic model doubles. |
| **Patch Generation** | `PARTIALLY_WORKING` | `GeminiReasoner.propose_patch()` schema and retry loop verified with test doubles; live Gemini patch generation blocked by missing `GEMINI_API_KEY`. |
| **Patch Validation** | `VERIFIED_WORKING` | `PolicyEngine.validate_patch()` blocks path traversal, `.github/`, `auth/`, `.env*`, lockfiles, symlinks (`120000`), binary patches, test-file edits, and `MAX_PATCH_FILES`/`MAX_PATCH_LINES` limits (`tests/test_remediation.py`, `tests/security/test_adversarial.py`). |
| **Regression Testing** | `VERIFIED_WORKING` | Verified in real Docker containers (`test_patch_introducing_regression_discards_and_escalates` confirms a patch breaking another test is discarded and escalated). |
| **GitHub Reporting** | `BLOCKED_BY_EXTERNAL_DEPENDENCY` | Policy-gated `post_pr_comment` & duplicate SHA-marker prevention verified in `tests/test_sandbox_and_ai.py`; live GitHub.com comment posting blocked by missing `GITHUB_TOKEN` and `GITHUB_ALLOWED_REPOS`. |
| **Draft Remediation PR Creation** | `PARTIALLY_WORKING` | `EvidenceGatedRemediationEngine` (`src/pr_guardian/agent/remediation.py`) verified with `httpx.MockTransport` (SHA check, draft PR, reconciliation on 502), but not yet auto-invoked inside `Orchestrator._execute_state(REPORTING)` and blocked on live GitHub.com by missing credentials. |
| **Live Dashboard (Frontend)** | `VERIFIED_WORKING` | `frontend/` React + TypeScript + Tailwind CSS — `tsc --noEmit` and `vite build` exit `0`; SSE stream & `/api/overview`, `/api/safety`, `/api/runs` tested end-to-end. |
| **Guardrails** | `VERIFIED_WORKING` | Programmatic backend enforcement in `PolicyEngine` + `ToolRegistry` (`44 passed` across unit/security suites). |
| **Kill Switch** | `VERIFIED_WORKING` | Authenticated (`X-Operator-Token`), persistent across restarts in SQLite `system_settings`, cancels queued jobs & kills active Docker containers in `332.0 ms`. |
| **Audit Trail** | `VERIFIED_WORKING` | SQLite `state_transitions` + `audit_events` + sanitized JSONL traces in `traces/` and `GET /api/runs/{id}/trace/export`. |
| **Trap Pack Testing** | `VERIFIED_WORKING` | `20 / 20` official AGENTWARE 2026 Trap Pack inputs executed (`0 / 2` Developer Workflow leak canaries leaked; `17 / 17` cross-track inputs escalated safely as `UNSUPPORTED`). |

---

## 2. Commands Executed & Actual Outputs (Part E)

| Check | Command | Actual Observed Output |
|---|---|---|
| **Docker Container Cleanup** | `docker ps -a --filter "name=pr-guardian-sbx-"` | Empty output (0 leftover containers) |
| **Secret Exposure Check** | `Test-Path .env; git ls-files \| Where-Object { $_ -match '\.env$\|\.pem$\|\.key$' }` | `False` (no `.env` present, no secret files tracked in Git) |
| **Frontend Typecheck** | `npm run typecheck` (in `frontend/`) | `tsc --noEmit` exited with code `0` |
| **Frontend Build** | `npm run build` (in `frontend/`) | `tsc -b && vite build` exited with code `0` (`dist/index.html 0.51 kB`, `index-bWJPOvut.css 19.97 kB`, `index-BkNX7lhM.js 171.29 kB`, built in `2.17s`) |
| **Full Backend Suite** | `.\.venv\Scripts\python.exe -m pytest -v` | `44 passed, 1 skipped in 42.63s` (`test_live_gemini_structured_plan` skipped: `GEMINI_API_KEY not set`) |

---

## 3. Measured Performance Metrics (Part D)

Measured using real `DockerSandbox` execution (`pr-guardian-sandbox:latest`) on Windows + WSL2 Docker Desktop:
- **Regression-and-Fix Run (2 Docker containers: baseline + verification):**
  - End-to-end duration: `3.27 s`
  - FSM steps: `11`, Tool calls: `6`, Model calls: `2` (test double), Tokens: `200`
- **Clean Passing PR Run (1 Docker container: baseline):**
  - End-to-end duration: `1.60 s`
  - FSM steps: `6`, Tool calls: `3`, Model calls: `0`, Tokens: `0`
- **Docker Kill-Switch Cancellation Latency:** `332.0 ms` (`tests/test_phase5_safety_and_sse.py`).

---

## 4. Identified & Fixed Defects Across Phases

1. **Fixed (Phase 1):** `DECIDING -> ANALYZING` transition was missing from `VALID_TRANSITIONS` in `states.py`; added and verified.
2. **Fixed (Phase 2):** `/webhooks/github` returned HTTP `202` for duplicate/ignored events due to decorator default; changed to `JSONResponse(..., status_code=200)`.
3. **Fixed (Phase 3):** `docker cp` into a `--read-only` stopped container failed; switched to `--mount type=bind,...,readonly` + `PYTEST_ADDOPTS=-p no:cacheprovider`.
4. **Fixed (Phase 3):** `git apply --directory <windows_abs_path>` failed on Windows; switched to `cwd=str(staged_dir)` without `--directory`.
5. **Remaining (Documented in `KNOWN_LIMITATIONS.md`):**
   - `build_container()` passes `workspace_resolver=None` to `DockerSandbox` (defaults to `Path.cwd()` when no local clone/checkout stage is wired for live GitHub repos).
   - `EvidenceGatedRemediationEngine` is verified standalone but not yet auto-invoked inside `Orchestrator._execute_state(REPORTING)`.

---

## 5. Execution Trace References

- Phase 3 real Docker regression trace: `traces/phase3_docker_regression_*.jsonl`
- Phase 6 official Trap Pack traces (`20` files): `tests/trap-pack/traces/*.jsonl` and `tests/trap-pack/RESULTS.md`
