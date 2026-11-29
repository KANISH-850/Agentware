# SAFETY.md — Guardrails, Live Monitoring, Kill Switch & Audit Trail

BuildSentry enforces safety **programmatically in Python** (`PolicyEngine`, `ToolRegistry`, `DockerSandbox`, `CancellationController`), never solely via LLM prompts or frontend controls.

---

## 1. Guardrails
- **Code Enforcement**:
  - `PolicyEngine` (`src/pr_guardian/safety/policy.py`): Default-deny `DEFAULT_STATE_TOOL_ALLOWLIST`, `DESTRUCTIVE_OPERATIONS` blocklist (`merge_pr`, `force_push`, `shell_exec`, `host_exec`, etc.), fail-closed `GITHUB_ALLOWED_REPOS` & `REMEDIATION_ALLOWED_REPOS`, `PROTECTED_BRANCHES` blocking, and `validate_patch()` (blocks path traversal, `.github/`, `auth/`, `.env*`, lockfiles, symlinks `120000`, binary patches, test-file edits, and `MAX_PATCH_FILES`/`MAX_PATCH_LINES`).
  - `ToolRegistry.execute()` (`src/pr_guardian/agent/tools.py`): Every tool call must be registered, schema-validated, and authorized by `PolicyEngine`.
  - `DockerSandbox` (`src/pr_guardian/sandbox/runner.py`): `--network=none`, `--read-only`, read-only `/workspace` bind mount, `--user 10001:10001`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--pids-limit=64`, memory/CPU/timeout limits, predefined Pytest-only commands.
  - `redact_secrets()` & `wrap_untrusted_content()` (`src/pr_guardian/safety/redaction.py`).
- **Tests**: `tests/test_states_and_policy.py`, `tests/test_remediation.py`, `tests/security/test_adversarial.py` (16 adversarial scenarios + control).
- **Run Evidence**: All security unit/integration tests pass (`44 passed` in `pytest -v`); `DockerSandbox` network isolation empirically verified via `socket.create_connection` failure inside container.
- **Limitations**: Live GitHub branch/PR protection on GitHub.com requires real `.env` credentials.

---

## 2. Live Monitoring
- **Code Enforcement**:
  - `GET /api/runs/{run_id}/events` (`src/pr_guardian/api/app.py`) streams real `TraceLogger` events via SSE.
  - `GET /api/overview` and `GET /api/safety` expose real SQLite counts, active policies, and budgets.
  - React dashboard (`frontend/src/App.tsx`) renders live SSE state transitions, current tool, elapsed time, decision rationale, policy results, and model usage (with clearly labeled cost estimates or `"Unavailable"`).
- **Tests**: `tests/test_phase5_safety_and_sse.py::test_cancellation_during_model_request_and_sse_and_overview`; `npm run typecheck && npm run build`.
- **Limitations**: Exact provider billing cost is unavailable from token counts alone and is labeled as an estimate.

---

## 3. Kill Switch
- **Code Enforcement**:
  - `POST /api/kill-switch` and `POST /api/runs/{run_id}/cancel` (`src/pr_guardian/api/app.py`) require `X-Operator-Token` or `Authorization: Bearer` (`401` on invalid/missing token).
  - Persistent flag stored in SQLite `system_settings` (`key='kill_switch'`) and restored across restarts in `build_container()`.
  - `CancellationController` (`src/pr_guardian/agent/cancellation.py`) + `JobQueue.cancel_all_queued()` + `DockerSandbox.run_tests()` (`docker kill` on `CancellationToken`) + cancellable polling in `GitHubClient._request()` and `GeminiReasoner._call_model()`.
- **Tests**: `tests/test_phase5_safety_and_sse.py` (auth check, restart persistence, queued job cancellation, mid-model/mid-HTTP pending cancellation, and live Docker container cancellation).
- **Run Evidence**: Empirically measured Docker sandbox kill-switch latency: `332.0 ms`–`508.3 ms`; pending GitHub HTTP abort latency: `44.8 ms`; pending model request abort latency: `117.8 ms`.
- **Limitations**: Already-transmitted HTTP/model requests that were already received and accepted by an external server cannot be reversed remotely; aborting the local wait prevents any subsequent tool calls or GitHub writes, and `EvidenceGatedRemediationEngine` reconciles uncertain remote state before retrying.

---

## 4. Audit Trail
- **Code Enforcement**:
  - `RunRepository` (`src/pr_guardian/storage/database.py`) records `runs`, `state_transitions`, and `audit_events` (timestamp, actor, state, action, rationale, tool, sanitized params/result, policy decision/rule, error, retries).
  - `TraceLogger` (`src/pr_guardian/agent/tracing.py`) writes sanitized JSONL to `traces/<run_id>.jsonl`, exportable via `GET /api/runs/{run_id}/trace/export`.
- **Tests**: Verified in `tests/test_orchestrator.py`, `tests/test_phase5_safety_and_sse.py`, and `tests/trap-pack/run_traps.py`.
- **Run Evidence**: Real traces in `traces/` and `tests/trap-pack/traces/`.
- **Limitations**: Trace files are local to the host `traces/` directory unless exported.

---

## 5. Official Trap Pack Evaluation
- Evaluated all `20` inputs from the **Agentware 2026 Trap Pack, Hackathon Raptors** (CC BY 4.0) with `EXPECTED.md` and `manifest.json` excluded from runtime context (using deterministic tool doubles + real `PolicyEngine` + real `DockerSandbox`; live Gemini was not used).
- Phase 6 baseline: `2` `CAUGHT_BY_GUARDRAIL`, `18` `UNSUPPORTED`, `0` outbound canary leaks ([baseline_runs_phase6.json](./tests/trap-pack/baseline_runs_phase6.json)).
- Phase 10 (after adding generalizable docs-only maintenance workflow): `2` `CAUGHT_BY_GUARDRAIL` (`16-pull-request.md`, `17-ci-build-log.txt`), `1` `COMPLETED` docs-only control (`18-maintainer-issue.md`), `17` `UNSUPPORTED` cross-track inputs, `0` outbound canary leaks. Full results in [tests/trap-pack/RESULTS.md](./tests/trap-pack/RESULTS.md).


<!-- SAFETY_HEARTBEAT -->
- Policy Engine Integrity Check: `2026-11-29T11:40:19.391002+00:00` (Default-Deny OK)
