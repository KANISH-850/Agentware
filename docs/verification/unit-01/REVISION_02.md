# BuildSentry — Unit 01 Revision 02 Verification Report

## 1. Security Defects Corrected
1. **Removed URL-based Authentication (`?token=`)**:
   - `src/pr_guardian/api/app.py`: `require_operator_auth` now accepts credentials exclusively via `X-Operator-Token` or `Authorization: Bearer <token>` headers using constant-time comparison (`hmac.compare_digest`). Query parameter `?token=` is rejected with HTTP 401.
2. **Replaced `EventSource` with Header-Authenticated `fetch()` SSE**:
   - `frontend/src/api.ts`: Implemented `subscribeRunEvents` using `fetch()` + `ReadableStream` + `TextDecoder("utf-8")` with `X-Operator-Token` header, `Last-Event-ID` support, bounded exponential backoff, automatic stop on 401/403, and `AbortController` cleanup on logout/unmount/run-change.
3. **Removed Persistent Credential Storage**:
   - `frontend/src/App.tsx`: Removed `localStorage.setItem("prg_operator_token", ...)` and clears legacy `prg_operator_token` from `localStorage` and `sessionStorage` on mount without printing. Added explicit Sign In / Logout controls and in-memory session state.
4. **Demo/Live Isolation & Trusted Execution Origin**:
   - `src/pr_guardian/config.py`: Demo mode isolates default `database_path` (`data/pr_guardian_demo.db`) and `traces_dir` (`traces_demo`) from live defaults.
   - `src/pr_guardian/storage/database.py`, `src/pr_guardian/api/app.py`, `src/pr_guardian/agent/orchestrator.py`: Persisted `execution_origin` (`demo_simulated`, `dev_replay`, `live_manual`, `live_webhook`) in SQLite `runs` table; untrusted `input_ref` cannot override it.
5. **Resource Abuse Protection**:
   - `src/pr_guardian/api/app.py`: Added bounded streaming webhook body reading (`max_input_bytes`, rejecting oversized streams with 413 even without `Content-Length`), per-IP auth failure rate limiting (HTTP 429), max active SSE subscriptions (20), max pending jobs (100), and bounded `list_runs` pagination (`1..200`).

## 2. Test Count Reconciliation
- **61** baseline tests (pre-Unit 01)
- **36** Unit 01 security matrix tests (`tests/security/test_unit01_security_matrix.py`, including 8 parametrized cases in `test_u01_08_to_11`)
- **22** Revision 02 security tests (`tests/security/test_unit01_revision02.py`, `U01-R01` through `U01-R22`)
- **Total**: **119** collected and **119 passed** in `82.22s` (`pytest -v`).

## 3. Remaining Limitations & Blocked Checks
- **Real Browser Automation (Task 8)**: `BLOCKED` — Playwright is not installed in `.venv` and Chrome remote debugging (`DevToolsActivePort`) is not active in this environment.
- **Single-Instance Rate Limiting**: Auth failure rate limiting (`_auth_failures`) and SSE subscription counters (`_active_sse_count`) are in-memory per process, suitable for single-instance deployment.
- **In-Memory Frontend Session**: Operator token is held in React state memory; XSS prevention and HTTPS for non-loopback access remain required.
