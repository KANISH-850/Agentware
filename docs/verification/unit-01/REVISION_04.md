# BuildSentry — Unit 01 Revision 04 Acceptance Report
## Independent Source Audit Defect Resolution & Empirical Verification

---

### 1. Defect Corrections Summary

#### Defect 1: Demo Mode Remote Mutation Bypass
- **File**: `src/pr_guardian/agent/remediation.py`, `src/pr_guardian/github/client.py`, `src/pr_guardian/agent/orchestrator.py`
- **Previous Observed**: Test-harness exception allowed remote mutations if both write flags were enabled in demo mode.
- **New Observed**: Demo mode unconditionally raises `PolicyViolationError("DEMO_MODE_MUTATION_BLOCKED")`. Zero HTTP mutation requests (`POST`, `PUT`, `PATCH`, `DELETE`) reach the transport.
- **Test**: `tests/security/test_unit01_revision04.py::test_defect_1_demo_mode_mutation_bypass_unconditionally_prohibited` (PASS, 0 mutation requests).

#### Defect 2: Demo Retains Real Credentials
- **File**: `src/pr_guardian/config.py`
- **Previous Observed**: `github_token` and `gemini_api_key` remained populated from environment in demo mode.
- **New Observed**: `validate_startup_configuration()` strips `github_token` and `gemini_api_key` to empty strings in demo mode, ensuring credential-free operation without live API reach.
- **Test**: `tests/security/test_unit01_revision04.py::test_defect_2_demo_mode_clears_live_credentials` (PASS).

#### Defect 3: Missing SQLite Schema Migration
- **File**: `src/pr_guardian/storage/database.py`
- **Previous Observed**: `OperationalError: table runs has no column named execution_origin` on existing databases.
- **New Observed**: Dynamic schema migration inspects `PRAGMA table_info(runs)` on connection initialization and executes `ALTER TABLE runs ADD COLUMN execution_origin TEXT NOT NULL DEFAULT 'legacy_unknown'`. Historical records preserved safely fail closed for mutations.
- **Test**: `tests/security/test_unit01_revision04.py::test_defect_3_sqlite_schema_migration_preserves_old_records` (PASS).

#### Defect 4: Demo/Live Storage Overlap
- **File**: `src/pr_guardian/config.py`
- **Previous Observed**: Changing only default paths allowed manual config to point demo and live to same paths.
- **New Observed**: Path normalization with `.resolve()` checks demo and live paths. Live startup raises `ValueError` if configured with demo database or demo traces paths.
- **Test**: `tests/security/test_unit01_revision04.py::test_defect_4_demo_and_live_storage_overlap_rejected` (PASS).

#### Defect 5: Invalid Browser Test Assertions
- **File**: `tests/security/browser_e2e_unit01.py`
- **Previous Observed**: 11 assertions had hardcoded `True` without checking DOM state.
- **New Observed**: All 25 browser tests execute real Chromium browser automation with genuine DOM element assertions, network tracking, request URL leak checks, and actual backend state queries.
- **Test**: `tests/security/browser_e2e_unit01.py` (25/25 PASSED).

#### Defect 6: Stale Responses After Logout
- **File**: `frontend/src/App.tsx`
- **Previous Observed**: Delayed asynchronous API calls could resolve after logout and repopulate state.
- **New Observed**: `sessionGenRef` generation counter tracks active session. Responses from previous sessions are discarded; active `AbortController` aborts pending requests; logout clears state immediately.
- **Test**: Browser test B25 and unit test `test_u01_r06_logout_terminates_active_sse_and_clears_data` (PASS).

#### Defect 7: Fail-Open Execution Provenance
- **File**: `src/pr_guardian/agent/remediation.py`, `src/pr_guardian/agent/orchestrator.py`
- **Previous Observed**: Logic checked `not in {"demo_simulated", "dev_replay"}`.
- **New Observed**: Strict allowlist: only `execution_origin in {"live_manual", "live_webhook"}` authorizes mutations. `demo_simulated`, `dev_replay`, `legacy_unknown`, or missing origins fail closed with `PolicyViolationError`.
- **Test**: `tests/security/test_unit01_revision04.py::test_defect_7_fail_closed_execution_provenance_rejects_non_allowlisted` (PASS).

#### Defect 8: Incomplete Queue Capacity
- **File**: `src/pr_guardian/api/app.py`
- **Previous Observed**: Only `POST /api/runs` checked queue limits; webhook ingress did not.
- **New Observed**: Centralized admission control `_MAX_PENDING_JOBS = 100` enforced on both manual and signed webhook entrypoints, returning HTTP 429 when capacity is reached.
- **Test**: `tests/security/test_unit01_revision04.py::test_defect_8_queue_capacity_admission_enforced_on_all_entrypoints` (PASS).

---

### 2. Comprehensive Backend & Browser Test Statistics
- **Total Backend Tests Collected**: 126
- **Total Backend Tests Passed**: 126 / 126 (100% PASS in 125.81s)
- **Chromium Browser E2E Tests (B01-B25)**: 25 / 25 (100% PASS)
- **Frontend Typecheck & Production Build**: PASS (0 errors, 1,578 modules)
- **Git History & Reachable Tree Secret Scan**: 0 leaks detected
