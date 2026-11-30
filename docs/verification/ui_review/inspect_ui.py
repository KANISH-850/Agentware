from pathlib import Path
from playwright.sync_api import sync_playwright

out = Path("docs/verification/ui_review")
out.mkdir(parents=True, exist_ok=True)

viewports = [
    ("desktop_1440", 1440, 900),
    ("laptop_1280", 1280, 800),
    ("tablet_1024", 1024, 768),
    ("tablet_768", 768, 1024),
    ("mobile_390", 390, 844),
    ("mobile_375", 375, 812),
    ("mobile_360", 360, 800),
]

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)

    page.goto("http://127.0.0.1:5173", wait_until="networkidle")
    inp = page.locator("input[type=password]")
    if inp.count() > 0:
        inp.first.fill("pr-guardian-local-operator")
        page.locator("button").first.click()
        page.wait_for_timeout(1500)

    for label, w, h in viewports:
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(300)
        dims = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        overflow = dims[0] > dims[1]
        page.screenshot(path=str(out / f"{label}.png"), full_page=False)
        print(f"{label}: scrollWidth={dims[0]} clientWidth={dims[1]} overflow={overflow}")
        assert not overflow, f"Overflow at {label}: {dims}"

    print("Console/Page errors:", len(errors), errors)
    assert len(errors) == 0, f"Console errors: {errors}"
    browser.close()
