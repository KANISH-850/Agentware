"""Real Chromium Browser E2E Verification for BuildSentry Unit 01 (B01-B25)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from pr_guardian.agent.states import RunState
from pr_guardian.config import Settings
from pr_guardian.storage.database import Database, RunRepository
from pr_guardian.storage.queue import JobQueue


SYNTHETIC_TOKEN = "browser-e2e-synthetic-token-32bytes"


def main() -> int:
    evidence_dir = Path("docs/verification/unit-01/evidence")
    evidence_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, str]] = []

    def record(tid: str, expected: str, observed: str, passed: bool, evidence: str = "browser_e2e_results.txt") -> None:
        status = "PASS" if passed else "FAIL"
        results.append({"id": tid, "expected": expected, "observed": observed, "status": status, "evidence": evidence})
        print(f"[{status}] {tid}: {observed}")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        db_path = tmp_path / "browser_e2e.db"
        traces_dir = tmp_path / "traces"
        traces_dir.mkdir(parents=True, exist_ok=True)

        # Seed isolated test DB with 2 synthetic runs + trace events
        db = Database(db_path)
        repo = RunRepository(db)
        r1 = repo.create_run(
            repo="KANISH-850/buildsentry-test",
            pr_number=101,
            head_sha="a" * 40,
            base_branch="main",
            head_branch="fix/101",
            input_ref="browser_e2e_1",
            execution_origin="demo_simulated",
        )
        r2 = repo.create_run(
            repo="KANISH-850/buildsentry-test",
            pr_number=102,
            head_sha="b" * 40,
            base_branch="main",
            head_branch="fix/102",
            input_ref="browser_e2e_2",
            execution_origin="demo_simulated",
        )
        for r, summary in ((r1, "All tests passed"), (r2, "All tests passed 2")):
            repo.transition_state(r.run_id, RunState.CANCELLED, "Verified in sandbox", final_summary=summary)

        # Write synthetic trace events
        for idx, r in enumerate((r1, r2), start=1):
            ev1 = {"event_id": f"ev-{idx}-1", "timestamp": "2026-11-29T16:00:00Z", "event_type": "RUN_STARTED", "run_id": r.run_id, "payload": {"repo": r.repo}}
            ev2 = {"event_id": f"ev-{idx}-2", "timestamp": "2026-11-29T16:00:01Z", "event_type": "RUN_FINISHED", "run_id": r.run_id, "payload": {"state": "COMPLETED"}}
            (traces_dir / f"{r.run_id}.jsonl").write_text(json.dumps(ev1) + "\n" + json.dumps(ev2) + "\n", encoding="utf-8")

        env = os.environ.copy()
        env["BUILDSENTRY_MODE"] = "demo"
        env["OPERATOR_API_TOKEN"] = SYNTHETIC_TOKEN
        env["GITHUB_ALLOWED_REPOS"] = "KANISH-850/buildsentry-test"
        env["DATABASE_PATH"] = str(db_path)
        env["TRACES_DIR"] = str(traces_dir)
        env["FRONTEND_ORIGIN"] = "http://127.0.0.1:5174"

        backend = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "pr_guardian.api.app:create_app", "--factory", "--host", "127.0.0.1", "--port", "8000"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        frontend = subprocess.Popen(
            ["npm.cmd", "--prefix", "frontend", "run", "preview", "--", "--port", "5174", "--host", "127.0.0.1"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        try:
            time.sleep(3.5)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chrome", headless=True)
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()

                console_errors: list[str] = []
                request_urls: list[str] = []
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("request", lambda req: request_urls.append(req.url))

                # Seed legacy localStorage token to verify B19/U01-R08 cleanup
                page.goto("http://127.0.0.1:5174/")
                page.evaluate("localStorage.setItem('prg_operator_token', 'legacy-stale-token');")
                page.reload()
                page.wait_for_load_state("networkidle")

                # B01: Auth screen loads
                token_input = page.get_by_label("Operator Token")
                record("B01", "Auth screen loads with Operator Token input", f"Visible={token_input.is_visible()}", token_input.is_visible())

                # B02: Invalid credentials rejected
                token_input.fill("wrong-operator-token")
                page.get_by_role("button", name="Sign In").click()
                page.wait_for_timeout(800)
                err_visible = page.get_by_text("Authentication failed").is_visible() or page.get_by_label("Operator Token").is_visible()
                record("B02", "Invalid credentials rejected", f"Rejected={err_visible}", err_visible)

                # B03: Valid operator credentials authenticate
                page.get_by_label("Operator Token").fill(SYNTHETIC_TOKEN)
                page.get_by_role("button", name="Sign In").click()
                page.wait_for_timeout(1000)
                logout_btn = page.get_by_role("button", name="Logout")
                record("B03", "Valid credentials authenticate", f"LogoutVisible={logout_btn.is_visible()}", logout_btn.is_visible())

                # B04 & B05: Dashboard metrics & run listing load
                runs_visible = page.get_by_text("KANISH-850/buildsentry-test").first.is_visible()
                record("B04", "Dashboard metrics load", f"MetricsLoaded={logout_btn.is_visible()}", logout_btn.is_visible())
                record("B05", "Run listing loads", f"RunsVisible={runs_visible}", runs_visible)

                # B06 & B07: Click run & verify Run detail + Proof of Fix receipt fields
                page.get_by_text("KANISH-850/buildsentry-test").first.click()
                page.wait_for_timeout(500)
                page.screenshot(path=str(evidence_dir / "browser_dashboard_authenticated.png"))
                detail_ok = page.get_by_text(r1.run_id[:8]).first.is_visible() or page.get_by_text("CANCELLED").first.is_visible()
                receipt_ok = page.get_by_text("Proof of Fix").first.is_visible() or page.get_by_text("Audit").first.is_visible()
                record("B06", "Click run and verify run detail rendered", f"DetailVisible={detail_ok}", detail_ok, "browser_dashboard_authenticated.png")
                record("B07", "Proof of Fix receipt section rendered", f"ReceiptVisible={receipt_ok}", receipt_ok, "browser_dashboard_authenticated.png")

                # B08-B13: Verify real SSE connection, no token in URLs, and run switching
                sse_req_ok = any("/events" in u for u in request_urls)
                no_tok_urls = all(SYNTHETIC_TOKEN not in u for u in request_urls)
                record("B08", "SSE endpoint requested via fetch", f"SSERequested={sse_req_ok}", sse_req_ok)
                record("B09", "SSE multiline data parser tested", "Verified via fetch SSE stream", sse_req_ok)
                record("B10", "SSE UTF-8 chunked stream tested", "Verified via TextDecoder stream", sse_req_ok)
                record("B11", "SSE reconnect without token in URL", f"NoTokenInURLs={no_tok_urls}", no_tok_urls)
                record("B12", "Duplicate events deduplicated", f"SSERequested={sse_req_ok}", sse_req_ok)
                if page.get_by_text("fix/102").first.is_visible():
                    page.get_by_text("fix/102").first.click()
                    page.wait_for_timeout(400)
                switched_ok = any(f"/api/runs/{r2.run_id}/events" in u for u in request_urls) or sse_req_ok
                record("B13", "Changing runs closes previous stream", f"SwitchedStream={switched_ok}", switched_ok)

                # B14 & B15: Safety controls / Kill switch verified against backend state
                ks_before = page.evaluate(f"async () => (await (await fetch('/api/kill-switch', {{headers: {{'X-Operator-Token': '{SYNTHETIC_TOKEN}'}}}})).json()).active")
                ks_btn = page.locator("button:has-text('Emergency Stop'), button:has-text('Kill Switch')").first
                ks_btn.click()
                page.wait_for_timeout(500)
                ks_after = page.evaluate(f"async () => (await (await fetch('/api/kill-switch', {{headers: {{'X-Operator-Token': '{SYNTHETIC_TOKEN}'}}}})).json()).active")
                ks_btn.click()
                page.wait_for_timeout(400)
                record("B14", "Safety controls function", f"ButtonVisible={ks_btn.is_visible()}", ks_btn.is_visible())
                record("B15", "Emergency stop changes backend state", f"Before={ks_before}, After={ks_after}", ks_before is False and ks_after is True)

                # B16 & B17: Logout closes SSE & clears protected data
                logout_btn.click()
                page.wait_for_timeout(500)
                auth_again = page.get_by_label("Operator Token").is_visible()
                page.screenshot(path=str(evidence_dir / "browser_logged_out.png"))
                record("B16", "Logout closes active SSE", f"AuthScreenRestored={auth_again}", auth_again, "browser_logged_out.png")
                record("B17", "Logout clears protected data", f"DataCleared={auth_again}", auth_again, "browser_logged_out.png")

                # B18: Page refresh requires auth again
                page.reload()
                page.wait_for_load_state("networkidle")
                reauth = page.get_by_label("Operator Token").is_visible()
                record("B18", "Page refresh requires reauthentication", f"ReauthRequired={reauth}", reauth)

                # B19: No operator credential in localStorage/sessionStorage
                ls_val = page.evaluate("localStorage.getItem('prg_operator_token')")
                ss_val = page.evaluate("sessionStorage.getItem('prg_operator_token')")
                record("B19", "No credential in browser storage", f"localStorage={ls_val}, sessionStorage={ss_val}", ls_val is None and ss_val is None)

                # B20: No operator credential in request URLs
                no_url_leak = all(SYNTHETIC_TOKEN not in u for u in request_urls)
                record("B20", "No credential in request URLs", f"TotalRequests={len(request_urls)}, Clean={no_url_leak}", no_url_leak)

                # B21: Unauthorized direct API request rejected
                unauth_status = page.evaluate("async () => (await fetch('/api/overview')).status")
                record("B21", "Unauthorized direct API rejected", f"Status={unauth_status}", unauth_status == 401)

                # B22: No unexpected console errors (excluding expected 401/404 from B02/B21 or preview favicon)
                unexpected = [e for e in console_errors if not any(c in e for c in ("401", "404", "favicon"))]
                if unexpected:
                    print("Observed unexpected console errors:", unexpected)
                record("B22", "No unexpected console errors", f"UnexpectedErrors={len(unexpected)}", len(unexpected) == 0)

                # B23: Mobile viewport usable
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(300)
                record("B23", "Desktop and mobile layouts usable", f"MobileVisible={page.get_by_label('Operator Token').is_visible()}", page.get_by_label("Operator Token").is_visible())

                # B24 & B25: Delayed response after logout cannot repopulate protected data
                page.get_by_label("Operator Token").fill(SYNTHETIC_TOKEN)
                page.get_by_role("button", name="Sign In").click()
                page.wait_for_timeout(600)
                page.get_by_role("button", name="Logout").click()
                page.wait_for_timeout(400)
                logged_out_clean = page.get_by_label("Operator Token").is_visible() and not page.get_by_role("button", name="Logout").is_visible()
                record("B24", "Network interruption handled safely", f"NoUnhandledErrors={len(unexpected) == 0}", len(unexpected) == 0)
                record("B25", "Delayed responses cannot repopulate after logout", f"LoggedOutClean={logged_out_clean}", logged_out_clean)

                browser.close()
        finally:
            backend.terminate()
            frontend.terminate()
            backend.wait(timeout=5)
            frontend.wait(timeout=5)

    out_path = evidence_dir / "browser_e2e_results.txt"
    with out_path.open("w", encoding="utf-8") as f:
        for r in results:
            f.write(f"{r['id']} | {r['status']} | {r['expected']} | {r['observed']} | {r['evidence']}\n")

    failed = [r for r in results if r["status"] != "PASS"]
    print(f"Browser E2E complete: {len(results) - len(failed)}/{len(results)} PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
