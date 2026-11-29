# BuildSentry — Hackathon Demo Script
**AGENTWARE 2026 | Developer Workflow Track**

> **Target duration:** ≤ 180 seconds (3 minutes)  
> **Tagline:** Detect. Diagnose. Repair. Verify.

---

## Pre-Recording Checklist (Complete BEFORE starting OBS/recording)

| # | Check | URL / Command |
|---|-------|---------------|
| 1 | Backend running | `http://127.0.0.1:8000/health` → `{"status":"ok"}` |
| 2 | Frontend running | `http://127.0.0.1:5173` |
| 3 | Webhook proxy running | `:8001` LISTENING |
| 4 | ngrok running | `ngrok http 8001` → note `https://<id>.ngrok-free.app` |
| 5 | GitHub webhook set | `github.com/KANISH-850/buildsentry-test/settings/hooks` → URL = `https://<id>.ngrok-free.app/webhooks/github` |
| 6 | Regression branch ready | `demo/tax-regression-v2` on `KANISH-850/buildsentry-test` |
| 7 | PR page pre-opened | `https://github.com/KANISH-850/buildsentry-test/compare/main...demo/tax-regression-v2` |
| 8 | Dashboard pre-opened | `http://127.0.0.1:5173` |

---

## Starting ngrok (Do this BEFORE recording)

```powershell
# In a NEW terminal window (not inside this workspace):
ngrok http 8001
```

Copy the `Forwarding` URL, e.g. `https://abc123.ngrok-free.app`.

Then go to: `https://github.com/KANISH-850/buildsentry-test/settings/hooks`  
Update the **Payload URL** to: `https://abc123.ngrok-free.app/webhooks/github`  
Make sure **Content type** is `application/json` and the secret matches `.env`.

---

## The Bug (Do NOT fix before recording)

**Branch:** `demo/tax-regression-v2`  
**File:** `src/pricing.py` — `apply_tax()` function  
**Bug:** Boundary condition uses `> 500` instead of `>= 500`  
**Effect:** `apply_tax(500.0)` returns `525.0` (5% rate) instead of `600.0` (20% rate)  
**Failing test:** `test_tax_standard_at_boundary` — `AssertionError: 525.0 != 600.0`  

The agent will discover this independently through Gemini reasoning + Docker execution.

---

## 180-Second Recording Script

### [0:00 – 0:20] Introduction (20 s)

> *Show the BuildSentry dashboard at `http://127.0.0.1:5173`*

**Say:**
> "This is BuildSentry — an autonomous PR remediation agent built for the AGENTWARE 2026 Hackathon. It detects failing CI, diagnoses root cause using Gemini, reproduces the failure in an isolated Docker sandbox, generates a minimal patch, and opens a remediation pull request — all without human intervention."

---

### [0:20 – 0:35] Show the Defect (15 s)

> *Switch to GitHub: `https://github.com/KANISH-850/buildsentry-test/compare/main...demo/tax-regression-v2`*

**Say:**
> "I've prepared a fresh regression branch. It introduces a tax boundary bug in `apply_tax()` — the condition uses strictly greater than 500 instead of greater than or equal to, so a subtotal of exactly 500 gets the wrong tax rate. The tests know the correct answer; the implementation doesn't."

---

### [0:35 – 0:45] Open the Pull Request (10 s)

> *Click "Create pull request" with title: `Fix: apply_tax boundary condition`*

**Say:**
> "I'm opening the pull request now. From this moment, BuildSentry takes over."

---

### [0:45 – 1:30] Autonomous Execution (45 s — watch the dashboard)

> *Switch back to `http://127.0.0.1:5173`*

**Say:**
> "The webhook fires. BuildSentry receives the event, fetches the diff and CI logs from GitHub, invokes Gemini to plan the investigation, clones the branch into an isolated Docker container with no network access, runs the test suite to reproduce the failure, identifies the boundary condition error, generates a corrective patch, validates it against safety policy, runs the full regression suite to confirm all tests pass, and opens a draft pull request with its findings."

> *(Let the timer and status bar on the dashboard narrate the progress)*

---

### [1:30 – 1:50] Show Results (20 s)

> *Switch to GitHub pulls: `https://github.com/KANISH-850/buildsentry-test/pulls`*

**Say:**
> "The remediation PR is open — created autonomously. Before: 1 test failing. After: all 9 tests passing. The patch changes one character: `>` to `>=`. That is BuildSentry's minimum-viable correction principle."

> *Open the new draft PR and show the diff*

---

### [1:50 – 2:10] Safety Kill-Switch (20 s)

> *Switch to terminal*

**Say:**
> "BuildSentry ships with an operator kill-switch. If a run needs to be aborted — for safety, cost, or policy — one API call terminates it within 500 milliseconds, even inside Docker."

```powershell
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/api/kill-switch" `
  -Headers @{"X-Operator-Token"="pr-guardian-local-operator"} `
  -ContentType "application/json" `
  -Body '{"active":true}'
```

> "The agent stops. No runaway processes."

> *(Re-enable immediately after)*
```powershell
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/api/kill-switch" `
  -Headers @{"X-Operator-Token"="pr-guardian-local-operator"} `
  -ContentType "application/json" `
  -Body '{"active":false}'
```

---

### [2:10 – 2:30] Dashboard Trace (20 s)

> *Switch to `http://127.0.0.1:5173` → click the run → show execution trace*

**Say:**
> "Every run is fully logged — Gemini calls, token usage, Docker stdout, patch diff, test results and timing. The execution trace is immutable; the agent cannot modify it after the fact."

---

### [2:30 – 3:00] Close (30 s)

> *Return to dashboard overview*

**Say:**
> "BuildSentry: Detect. Diagnose. Repair. Verify. Autonomous PR remediation powered by Gemini, running safely inside Docker, with zero human intervention required. 61 backend tests passing. Source available at github.com/KANISH-850/Agentware. Thank you."

---

## Kill-Switch Demo (Standalone — Optional Segment)

To show the kill-switch without an active autonomous run:

1. Start a slow test fixture by pushing a branch with `time.sleep(30)` in a test.
2. Open a PR — the agent picks it up and starts.
3. While it runs, fire the kill command above.
4. The dashboard shows the run as `KILLED` within ~500 ms.

---

## URLs Quick Reference

| Resource | URL |
|----------|-----|
| Dashboard | `http://127.0.0.1:5173` |
| Backend health | `http://127.0.0.1:8000/health` |
| API docs | `http://127.0.0.1:8000/docs` |
| Webhook proxy | `http://127.0.0.1:8001` |
| ngrok dashboard | `http://127.0.0.1:4040` |
| Test repo PRs | `https://github.com/KANISH-850/buildsentry-test/pulls` |
| New PR page | `https://github.com/KANISH-850/buildsentry-test/compare/main...demo/tax-regression-v2` |
| Main repo | `https://github.com/KANISH-850/Agentware` |

---

## Post-Demo Verification (Optional — for judges)

```powershell
# Confirm the latest run in the database
Set-Location E:\VS_CODE\Agentware
.\.venv\Scripts\python.exe -c "
import sqlite3, json
conn = sqlite3.connect('data/pr_guardian.db')
row = conn.execute('SELECT id, pr_number, status, duration_seconds, gemini_calls FROM runs ORDER BY created_at DESC LIMIT 1').fetchone()
print('Latest run:', row)
"
```

---

> **Generated:** 2026-11-28  
> **Version:** v1.4-final-demo  
> **Status:** Ready for recording
