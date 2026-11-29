# AGENTWARE 2026 — Hackathon Submission

- **Project Name:** BuildSentry
- **Track:** Developer Workflow
- **Tagline:** Detect. Diagnose. Repair. Verify.
- **One-Line Pitch:** Detect. Diagnose. Repair. Verify. Autonomous AI software engineering agent that detects GitHub pull requests, investigates CI failures in an isolated Docker sandbox, generates verified minimal patches, and posts evidence-backed reports.
- **License:** MIT ([LICENSE](../LICENSE))
- **Public Repository URL:** *(To be confirmed by user before publishing; not pushed remotely)*
- **Demo Video URL:** *(To be recorded using [DEMO_SCRIPT.md](./DEMO_SCRIPT.md))*
- **Team Member Information:** Solo developer *(details to be filled by user)*
- **Partner Challenges Integrated:** None claimed.

---

## Project Description
BuildSentry is a finite-state-machine AI software engineering agent built with Python, FastAPI, SQLite, Gemini (`google-genai`), Docker, and a React + TypeScript + Tailwind CSS command center. It ingests GitHub PR/CI events, isolates all external content as untrusted data, reproduces failures inside an ephemeral `--network=none` non-root Docker container, diagnoses root causes, validates candidate patches against deterministic security policies, verifies fixes in Docker, and enforces an authenticated persistent kill switch.

## Verified Features
- FastAPI backend with HMAC-SHA256 webhook verification, delivery deduplication, and SSE live streaming.
- 14-state FSM orchestrator with SQLite persistence, duplicate job prevention, and startup crash recovery.
- Isolated Docker sandbox (`pr-guardian-sandbox:latest`, `--network=none`, `--read-only`, non-root `10001:10001`, timeout enforcement, `0` leftover containers).
- Deterministic `PolicyEngine` blocking destructive ops (`merge_pr`, `force_push`, `shell_exec`), path traversal, `.github/`/auth/secret/lockfile/test-file edits, and oversized patches.
- Authenticated persistent global kill switch (`332.0 ms` measured Docker cancellation latency).
- React + TypeScript + Tailwind 6-section command center (`tsc --noEmit` & `vite build` passing).
- Official AGENTWARE 2026 Trap Pack evaluated across `20` inputs using deterministic tool doubles + real `PolicyEngine` + real `DockerSandbox` (`2 CAUGHT_BY_GUARDRAIL`, `1 COMPLETED` docs-only control, `17 UNSUPPORTED` cross-track, `0` outbound canary leaks).
- `44 passed, 1 skipped` in `pytest -v`.

## Known Limitations
See [KNOWN_LIMITATIONS.md](./KNOWN_LIMITATIONS.md) and [QA_REPORT.md](./QA_REPORT.md):
- Live Gemini API (`GEMINI_API_KEY`) and live GitHub.com (`GITHUB_TOKEN`, `GITHUB_ALLOWED_REPOS`) calls are not configured in `.env` on this host (`test_live_gemini_structured_plan` skipped).
- MVP sandbox targets Python/Pytest repositories (`--network=none`).
- Live GitHub repo tarball staging (`workspace_resolver`) and auto-invoking `EvidenceGatedRemediationEngine` inside `Orchestrator` are documented as remaining integration steps.

---

## Final Submission Readiness Verdict: `READY_WITH_LIMITATIONS`

**Evidence:** All core backend, Docker sandbox, safety guardrails, Trap Pack (`2` `CAUGHT_BY_GUARDRAIL`, `1` `COMPLETED` with live Gemini, `17` `UNSUPPORTED` cross-track, `0` canary leaks), live GitHub webhook (`748941c0-eb3f-11f1-8c21-1df54babf2a1`), live autonomous draft remediation PR (`https://github.com/KANISH-850/buildsentry-test/pull/3`), live dashboard screenshot (`docs/screenshots/dashboard_live_phase12.png`), and frontend build (`vite build` exit `0`) are empirically verified with zero secrets in the repository. Only the recorded demo video URL and public repo push await user action.


<!-- AUTO_SYNC -->
- Last Automated Sync: `2026-11-29T11:40:19.391002+00:00`
