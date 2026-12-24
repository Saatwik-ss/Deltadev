"""Local demo smoke test. Never logs in to a real broker."""

import os
from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console", lambda msg: print(msg.text[:160]) if msg.type == "error" else None
    )
    page.set_default_timeout(5500)
    page.goto(f"http://127.0.0.1:{os.getenv('DESK_DEV_PORT', '8877')}/")
    page.wait_for_timeout(850)
    folder = Path(__file__).parent / ".cache"
    folder.mkdir(exist_ok=True)
    print(page.inner_text("body")[:180], errors)
    assert not errors, errors
    page.screenshot(path=folder / "web.png")
    assert page.locator("#mode").inner_text() == "Demo · Paper"
    page.click("#review")
    page.click("#submit")
    assert "Paper fill" in page.inner_text("#records")
    page.click('[data-view="market"]')
    page.click("#search")
    page.fill("#query", "INFY")
    page.click("#results button")
    assert "INFY" in page.inner_text("#symbol")
    page.click("#chainTab")
    page.locator("#levels button").first.click()
    page.click("#sell")
    page.click("#review")
    page.click("#close")
    page.click("#settings")
    assert page.is_disabled("#toggle")
    page.select_option("#brokerSelect", "Upstox")
    assert page.inner_text("#authBtn") == "Continue to Upstox"
    assert "Upstox" in page.inner_text("#detailsText")
    page.select_option("#brokerSelect", "FYERS")
    assert page.inner_text("#authBtn") == "Continue to FYERS"
    page.click("#close")
    for width in [1120, 920, 390, 360]:
        page.set_viewport_size({"width": width, "height": 860})
        page.wait_for_timeout(150)
        page.screenshot(path=folder / f"web-{width}.png", full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors, errors
    browser.close()
    print("Web smoke checks passed")
