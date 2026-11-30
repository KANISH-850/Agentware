# BuildSentry — AGENTWARE 2026 Submission

- **Project**: BuildSentry
- **Tagline**: *Don't trust the suggestion. Trust the evidence.*
- **Track**: Developer Workflow
- **Team**: Solo participant
- **Repository**: https://github.com/KANISH-850/Agentware

## Project Description
BuildSentry is an evidence-gated autonomous software remediation agent that independently detects, diagnoses, repairs, and verifies GitHub regressions in isolated Docker sandboxes before publishing a draft fix.

## Problem Solved
AI coding assistants often propose plausible-looking patches that fail tests, hallucinate APIs, or introduce regressions. BuildSentry enforces a strict deterministic gate: no patch is published unless it reproduces a real failure in an isolated `--network none` Docker container, passes post-patch verification, passes policy checks, and produces a verifiable Proof-of-Fix receipt.

## Autonomous Workflow
1. **Signed Webhook Ingestion**: HMAC-SHA256 verified GitHub `pull_request` webhook via restricted ingress proxy (`8001` → `8000`).
2. **Baseline Reproduction**: Runs repository tests in an ephemeral `pr-guardian-sandbox:latest` container (`--network none`).
3. **AI Diagnosis & Patching**: Invokes Gemini to diagnose the root cause and generate a minimal candidate diff.
4. **Policy & Verification Gate**: Validates patch against policy rules and re-runs tests in Docker.
5. **Draft Remediation PR**: Publishes a corrective commit on a `pr-guardian/...` branch and opens a draft PR (never auto-merges).

## Actual Competitive Achievements
- **Live Autonomous Repair (PR #6 → Draft PR #7)**: `run_id: 2c964ecf-8a47-4f8f-afae-cbab244605c7`, **22.07s**, `COMPLETED` ([live_repair_pr6.json](docs/evidence/live_repair_pr6.json)).
- **Live Clean PR Verification (PR #5)**: `run_id: cdc1f08d-8652-4e07-a9aa-71a22d021a88`, **8.10s**, `COMPLETED` ([live_clean_pr5.json](docs/evidence/live_clean_pr5.json)).
- **Independent Receipt Verifier**: [scripts/verify_receipt.py](scripts/verify_receipt.py) verified 6/6 structural, hash, and consistency test cases.
- **Safety & Security Hardening**: Demo/live storage isolation, `kill_switch` enforcement, `remediation_allowed_repos` allowlist, atomic queue admission, and operator token authentication.

## Technology Stack
- **Backend**: Python 3.13, FastAPI, SQLite, Pydantic, `httpx`, `google-genai`
- **Sandbox**: Docker (`pr-guardian-sandbox:latest`, `--network none`)
- **Frontend**: React 19, TypeScript, Vite

## Safety Mechanisms
- **Emergency Kill Switch**: Persistent `kill_switch` blocks new tool/GitHub mutations and cancels active runs.
- **Repository Allowlists**: Separate `GITHUB_ALLOWED_REPOS` and `REMEDIATION_ALLOWED_REPOS` (empty = deny all).
- **Demo/Live Isolation**: Demo mode strips live credentials and isolates storage paths.

## Demo Video
- *[Demo video placeholder — 175-second recording script in [docs/DEMO_SCRIPT_175S.md](docs/DEMO_SCRIPT_175S.md)]*

## Setup Instructions
See [README.md](README.md) for the reproducible Judge Quickstart (Python 3.13+, Node.js 20+, Docker Desktop).

## Execution Evidence Links
- [docs/evidence/live_repair_pr6.json](docs/evidence/live_repair_pr6.json)
- [docs/evidence/live_clean_pr5.json](docs/evidence/live_clean_pr5.json)
- [docs/COMPETITIVE_EVALUATION.md](docs/COMPETITIVE_EVALUATION.md)
- [docs/evidence/final_benchmark.json](docs/evidence/final_benchmark.json)

## Known Limitations
- Multi-file live autonomous repair and standalone Docker container termination latency were not executed in Stage 3 (`NOT TESTED`).
- Cancelling a Python `Future` around a synchronous network call stops retries but does not physically abort an in-flight TCP socket or reverse remote operations already accepted by GitHub.
