from pathlib import Path
from playwright.sync_api import sync_playwright

out = Path("docs/verification/ui_review")
out.mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle")
    page.screenshot(path=str(out / "final_login_light.png"))
    page.locator("#operator-token").fill("buildsentry-live-op-2026-secret")
    page.locator("button[type=submit]").click()
    page.wait_for_timeout(1500)
    page.screenshot(path=str(out / "final_mission_control_light.png"))
    page.locator("button[title='Toggle theme']").click()
    page.wait_for_timeout(400)
    page.screenshot(path=str(out / "final_mission_control_dark.png"))
    print("Heading:", page.locator("h1").first.inner_text())
    print("Errors:", len(errors), errors)
    browser.close()
