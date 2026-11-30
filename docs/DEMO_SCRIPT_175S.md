# BuildSentry — 175-Second Demo Script

- **0:00–0:20 — Problem & Solution**: Introduce BuildSentry (*"Don't trust the suggestion. Trust the evidence."*). Show the dashboard (`http://127.0.0.1:5173`).
- **0:20–0:45 — Autonomous GitHub Trigger**: Open a failing pricing regression PR on `KANISH-850/buildsentry-test`. Show the signed webhook arriving via `ngrok` → `8001` → `8000`.
- **0:45–1:25 — Live Diagnosis, Docker & Repair**: Watch SSE live state transitions (`VALIDATING` → `GATHERING_CONTEXT` → `PLANNING` → `VERIFYING` → `REMEDIATING` → `COMPLETED`).
- **1:25–1:55 — Draft PR & Proof of Fix**: Open the generated Draft Remediation PR on GitHub, show the 1-line `max()` → `min()` fix, and run `python scripts/verify_receipt.py` on the receipt.
- **1:55–2:25 — Emergency Kill Switch**: Toggle the Emergency Stop in the dashboard, showing immediate mutation blocking.
- **2:25–2:55 — Measured Reliability & Wrap-up**: Show `docs/COMPETITIVE_EVALUATION.md` (8.10s clean PR, 22.07s live repair, 0 unauthorized side effects).
