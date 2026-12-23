"""Exercise research in a fresh Chrome context, without any external data requests."""

import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

folder = Path(__file__).parent / ".cache"
folder.mkdir(exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 920})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console", lambda msg: print(msg.text[:250]) if msg.type == "error" else None
    )
    page.set_default_timeout(12000)
    page.goto(f"http://127.0.0.1:{os.getenv('DESK_DEV_PORT', '8877')}/")
    page.wait_for_selector("#review:enabled")
    assert "Demo" in page.inner_text("#mode")
    page.click("#review")
    page.click("#submit")
    page.click('[data-view="research"]')

    def check(selector, name, timeout=12000):
        try:
            page.wait_for_selector(selector, timeout=timeout)
        except Exception:
            print(errors, page.inner_text("#research")[:1100])
            raise
        print(name, page.inner_text("#study"), errors)
        assert not errors
        page.screenshot(path=folder / (name + ".png"))
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")

    check("#equityCurve svg", "strategy")
    with page.expect_download() as f:
        page.click("#snapshot")
    snapshot = json.loads(f.value.path().read_text())
    assert snapshot["result"]["log"]
    page.click('[data-tool="signals"]')
    check("#signalLogin", "signals-offline")
    assert not page.is_visible("#liveStrip")
    assert not page.locator("#signalBoard").count()
    page.click('[data-tool="factors"]')
    page.fill("#events", "2026-01-05, Test dividend")
    page.click("#compute")
    check('#output td:text("Test dividend")', "factors")
    page.click('[data-tool="portfolio"]')
    check("#portCurve svg", "portfolio")
    page.select_option("#objective", "sharpe")
    page.click("#compute")
    check("#portDD svg", "sharpe")
    page.click('[data-tool="options"]')
    check("#smile svg", "options")
    page.locator(".chainQty").first.fill("2")
    page.click("#compute")
    check("#payoff svg", "payoff")
    assert page.locator(".chainQty").first.input_value() == "2"
    page.click('[data-tool="journal"]')
    check('#output td:text("Paper")', "journal")
    assert "Prediction" in page.inner_text("#output")
    page.locator("[data-settle]").first.click()
    page.fill("#matchDay", "2026-01-15")
    page.fill("#m0", "100")
    page.fill("#m1", "101")
    page.click("#match button")
    assert "Outcome recorded" in page.inner_text("#labStatus")
    with page.expect_download() as j:
        page.click("#snapshot")
    journal = json.loads(j.value.path().read_text())
    assert any(r.get("session") == "2026-01-15" for r in journal["rows"])
    page.set_input_files("#restoreJournal", str(j.value.path()))
    page.wait_for_selector('#labStatus:text("Merged 0")')
    page.click('[data-tool="strategy"]')
    page.select_option("#labSource", "import")
    page.set_input_files("#labFile", str(f.value.path()))
    check("#equityCurve svg", "import")
    with page.expect_download() as replay:
        page.click("#snapshot")
    repeat = json.loads(replay.value.path().read_text())
    assert repeat["result"]["stats"] == snapshot["result"]["stats"]
    for width in [1120, 920, 710, 390, 360]:
        page.set_viewport_size({"width": width, "height": 860})
        page.wait_for_timeout(200)
        page.screenshot(path=folder / f"lab-{width}.png", full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), width
    page.set_viewport_size({"width": 1440, "height": 920})
    # Load two instruments from a CSV and use the imported history with the SDK.
    csv = ["symbol,date,open,close"]
    for symbol, bars in snapshot["input"]["series"].items():
        csv.extend(f"{symbol},{b['date']},{b['open']},{b['close']}" for b in bars)
    with page.expect_response("**/api/lab/backtest") as response:
        page.set_input_files(
            "#labFile",
            {
                "name": "history.csv",
                "mimeType": "text/csv",
                "buffer": "\n".join(csv).encode(),
            },
        )
    assert response.value.ok
    check("#equityCurve svg", "csv")
    with page.expect_download() as watch:
        page.click("#exportWatch")
    assert "NSE:RELIANCE-EQ" in watch.value.path().read_text()
    page.click('[data-tool="explorer"]')
    check("#arg0", "catalog")
    assert page.input_value("#routeList") == "/technical/sma"
    page.get_by_role("combobox", name="chart", exact=True).select_option("true")
    page.click("#compute")
    check("[data-detail]", "explorer", 120000)
    page.frame_locator("#plotResult iframe").locator(".main-svg").first.wait_for(
        timeout=30000
    )
    page.screenshot(path=folder / "plotly.png")
    page.fill("#commandFilter", "rss_providers")
    page.wait_for_selector('#study:text("news.rss_providers")')
    page.click("#compute")
    check("[data-detail]", "rss")
    page.click('[data-view="market"]')
    page.wait_for_selector("#review:enabled")
    assert not errors, errors
    browser.close()
    print("Research smoke checks passed")
