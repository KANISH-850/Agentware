# PR Guardian — Live End-to-End GitHub & Gemini Demonstration Report

**Date:** 2026-11-28  
**Authorized Demo Repository:** `KANISH-850/buildsentry-test` (Private sandbox repository; `KANISH-850/Agentware` untouched)  
**Mode:** 100% Live Execution (Real GitHub Webhook via restricted ngrok ingress + Real `gemini-3.1-flash-lite` + Real `--network=none` Docker Sandbox + Real GitHub Draft PR)

---

## 1. Fixture Setup
- **Baseline (`main`)**: `8bb51e47b1ef1e3da0c00ad9b1606b74813589c2` (`src/pricing.py`, `tests/test_pricing.py`, `pyproject.toml`; `4 passed in 0.24s` inside `pr-guardian-sandbox:latest`).
- **Regression Branch (`demo/pricing-regression`)**: `4e97573df5cebf0f72620815c77f3610cc70bc38` (changed `min(raw_discount, max_discount_amount)` to `max(...)`; `3 failed, 1 passed in 0.36s` inside `pr-guardian-sandbox:latest`).

## 2. Live Autonomous Remediation Run (`72d2ed8b-1602-4cc7-8d5c-a1e912257db5`)
- **Original PR**: `https://github.com/KANISH-850/buildsentry-test/pull/1` (`demo/pricing-regression` → `main`)
- **Webhook Delivery ID**: `748941c0-eb3f-11f1-8c21-1df54babf2a1` (`simulated_dev_replay: false`)
- **Model Identifier & Usage**: `gemini-3.1-flash-lite` — `2` model calls, `2,834` tokens (`~$0.000425 est.`)
- **Execution Duration**: `45.23 s` (`15:22:01.54` → `15:22:46.77` UTC)
- **Root Cause Finding**: `applied_discount = max(raw_discount, max_discount_amount)` applies `max_discount_amount` as a floor instead of a ceiling.
- **Candidate Patch Diff**:
  ```diff
  --- a/src/pricing.py
  +++ b/src/pricing.py
  @@ -21,5 +21,5 @@
  
       subtotal = unit_price * quantity
       raw_discount = subtotal * (discount_percent / 100.0)
  -    applied_discount = max(raw_discount, max_discount_amount)
  +    applied_discount = min(raw_discount, max_discount_amount)
       return round(subtotal - applied_discount, 2)
  ```
- **Before / After Sandbox Test Results**: Baseline `exit_code=1` (`3 failed, 1 passed`) → Verified `exit_code=0` (`4 passed`).
- **Published Remediation**:
  - **Agent-Owned Branch**: `pr-guardian/fix-pr-1-4e97573-72d2ed`
  - **Fix Commit SHA**: `a851ed91a4d9a8022510024d929f142cdd44f1d2`
  - **Draft Remediation PR**: `https://github.com/KANISH-850/buildsentry-test/pull/3` (`draft: true`, `base: demo/pricing-regression`)
- **Final Agent State**: `COMPLETED`
- **Sanitized Trace**: `traces/live/72d2ed8b-1602-4cc7-8d5c-a1e912257db5.jsonl`
- **Live Dashboard Screenshot**: `docs/screenshots/dashboard_live_phase12.png`

*(Note: Earlier failed/escalated live attempts `e296bdf4`, `ad5ffaa3`, and `0e378e74` are also preserved in `traces/` and documented as the real bugs fixed during Phase 12: `git apply` off-by-1 hunk header fallback and `post_pr_comment` branch-prefix policy exemption.)*
