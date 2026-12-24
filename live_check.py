"""Chrome smoke test with every broker interaction intercepted. Run on the local demo only."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

provider = os.getenv("DESK_TEST_BROKER", "FYERS")
pool = "upstox" if provider == "Upstox" else "data"
folder = Path(__file__).parent / ".cache"
folder.mkdir(exist_ok=True)
symbols = ["NSE:NIFTY50-INDEX", "NSE:NIFTYBANK-INDEX"]
minute = int(datetime(2026, 1, 14, 5, 30, tzinfo=UTC).timestamp())
prices = [25000, 55000]
state = {"polls": 0, "stale": False, "expired": False, "quotes": 0, "history": 0}
errors = []
sockets = []
watches = []


def push(kind, data, second=9):
    sockets[-1].send(json.dumps({"type": kind, "data": data, "asOf": minute + second}))


def connect(ws):
    sockets.append(ws)

    def receive(raw):
        command = json.loads(raw)
        if command.get("type") == "watch":
            assert command["scope"] == "fixture"
            watches.append(command)
            push("heartbeat", {"feed": "Streaming", "marketOpen": True}, 6)
            if not command["research"]:
                return
        elif command != {"type": "refresh"}:
            errors.append("Unexpected WebSocket command")
            return
        if state["expired"]:
            ws.close(code=4401)
        else:
            report = fixture()
            push("report", report, report["asOf"] - minute)

    ws.on_message(receive)


def send_prices(step):
    push(
        "ticks",
        {
            s: {"stamp": minute + step, "price": prices[i] + (1 - 2 * i) * step}
            for i, s in enumerate(symbols)
        },
        step,
    )


def fixture():
    state["polls"] += 1
    stamp = minute + min(50, 5 + state["polls"])
    calls = []
    indices = []
    for i, s in enumerate(symbols):
        idx = 1 - 2 * i
        entry = prices[i]
        hits = 0
        for j in [0, 5, 6, 7]:
            when = minute - j * 60
            right = (j + i) % 3 != 0 if j else None
            if right:
                hits += 1
            points = (7 if right else -4) if j else None
            calls.append(
                {
                    "symbol": s,
                    "model": "ridge-5m-v1",
                    "minute": when,
                    "issued": when + 5,
                    "tick": when + 4,
                    "target": when + 300,
                    "entry": entry,
                    "forecast": idx * 0.0004,
                    "close": (entry + idx * points if j else None),
                    "direction": "Down" if i else "Up",
                    "regime": "Sideways",
                    "actual": (idx * points / entry if j else None),
                    "correct": right,
                    "points": points,
                    "state": ("Hit" if right else "Miss") if j else "Open",
                }
            )
        indices.append(
            {
                "symbol": s,
                "tick": {
                    "price": entry + idx * state["polls"],
                    "stamp": stamp - (35 if state["stale"] else 1),
                },
                "stats": {
                    "hits": hits,
                    "scored": 3,
                    "accuracy": hits / 3,
                    "pending": 1,
                    "points": hits * 7 - (3 - hits) * 4,
                },
                "status": "Recorded",
            }
        )
    rows = [
        {
            "symbol": "NSE:NIFTY26JAN25000CE",
            "time": minute + 5,
            "qty": 5,
            "price": 150,
            "side": 1,
            "product": "INTRADAY",
            "slippageBp": None,
            "matchedQty": 0,
            "balance": 5,
            "context": "Up",
            "signalTime": minute + 5,
            "realized": None,
        }
    ]
    return {
        "asOf": stamp,
        "feed": "Streaming",
        "marketOpen": True,
        "indices": indices,
        "calls": sorted(calls, key=lambda r: -r["minute"]),
        "trades": {"asOf": minute + 4, "rows": rows, "error": None, "skipped": 0},
    }


def route(r):
    req = r.request
    name = urlsplit(req.url).path.removeprefix("/api/")
    if req.method == "GET" and name == "status":
        body = {
            "connected": True,
            "broker": provider,
            "upstox": provider == "Upstox",
            "configured": True,
            "journalScope": "fixture",
            "suffix": "123",
            "policy": None,
            "armedUntil": None,
        }
    elif req.method == "GET" and name == "instruments":
        body = {
            "items": [
                {
                    "symbol": s,
                    "kind": "INDEX",
                    "ticker": "NIFTY",
                    "lot": 1,
                    "tick": 0.05,
                    "venue": "NSE",
                    "name": s,
                }
                for s in symbols
            ]
        }
    elif req.method == "GET" and name == "quote":
        state["quotes"] += 1
        if state["quotes"] == 1:
            r.fulfill(status=429, headers={"Retry-After": "2"}, body="Rate limited")
            return
        body = {
            "received": datetime.now(UTC).isoformat(),
            "quotes": {
                s: {"price": p, "change": 0, "pct": 0} for s, p in zip(symbols, prices)
            },
        }
    elif req.method == "GET" and name == "history":
        state["history"] += 1
        if state["history"] == 1:
            r.fulfill(
                status=429,
                json={"pool": pool, "retryAfter": 2, "error": "Rate limited"},
            )
            return
        body = {
            "bars": [
                [minute - 86400 * i, 24999, 25010, 24998, 25000 + i % 4, 10]
                for i in range(124, 0, -1)
            ]
        }
    elif req.method == "POST" and name == "lab/backtest":
        r.continue_()
        return
    else:
        errors.append("Unexpected request " + req.method + " " + name)
        r.abort()
        return
    r.fulfill(json=body)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 950})
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(9000)
    page.route("**/api/**", route)
    page.route_web_socket("**/ws/terminal", connect)
    page.add_init_script(
        """sessionStorage.setItem("dd-journal-1-fixture",JSON.stringify([
        {kind:"Prediction",source:"FYERS",recorded:"2026-01-10T10:20:00Z",asOf:"2026-01-10",symbol:"NSE:NIFTY50-INDEX",strategy:"ridge",direction:"Up",costs:{tax:1,broker:1,slip:1}},
        {kind:"Prediction",source:"Imported",recorded:"2026-01-10T10:20:00Z",asOf:"2026-01-10",symbol:"NSE:NIFTY50-INDEX",strategy:"ridge",direction:"Up",costs:{tax:1,broker:1,slip:1}}
    ]))""".replace("FYERS", provider)
    )
    try:
        page.goto(f"http://127.0.0.1:{os.getenv('DESK_DEV_PORT', '8896')}/")
        page.wait_for_selector('#brokerRetry:has-text("retries in")')
        assert state["quotes"] == 1 and state["history"] == 0
        assert page.is_hidden("#spotStale")
        page.wait_for_selector('#feed:has-text("REST quotes")')
        page.wait_for_selector('#brokerRetry:has-text("retries in")')
        page.wait_for_selector("#spotStale")
        assert "25,000.00" in page.inner_text("#spot")
        page.wait_for_selector('#brokerRetry:has-text("1s")')
        assert state["history"] == 1 and state["quotes"] == 2
        page.wait_for_selector("#brokerRetry", state="hidden")
        page.wait_for_selector("#spotStale", state="hidden")
        assert state["history"] == 2 and state["quotes"] == 3
        assert watches and not watches[-1]["research"]
        send_prices(6)
        page.wait_for_selector('#spot:has-text("25,006.00")')
        assert "WebSocket" in page.inner_text("#feed")
        assert provider in page.inner_text("#feed")
        push(
            "heartbeat",
            {"marketOpen": True, "feed": "Streaming", "retry": {pool: 1}},
            6,
        )
        page.wait_for_selector("#brokerRetry")
        assert page.is_hidden("#spotStale")
        page.wait_for_selector("#brokerRetry", state="hidden")
        page.wait_for_timeout(4500)
        assert state["quotes"] == 3
        page.click('[data-view="research"]')
        page.click('[data-tool="signals"]')
        page.wait_for_selector("#hitHistory svg")
        assert page.locator(".signalNow b").all_inner_texts() == ["Up", "Down"]
        assert "66.67%" in page.inner_text("#signalsNow")
        assert page.evaluate(
            "JSON.parse(sessionStorage.getItem('dd-journal-1-fixture'))[0].session==='2026-01-11'"
        )
        assert page.evaluate(
            "JSON.parse(sessionStorage.getItem('dd-journal-1-fixture'))[1].actual==null"
        )
        for step in [10, 11, 12, 13]:
            send_prices(step)
        page.wait_for_selector('#signalsNow strong:has-text("25,013.00")')
        assert "Open 13.00 pts" in page.inner_text("#signalsNow")
        assert state["polls"] == 1
        push("ticks", {symbols[0]: {"price": 100, "stamp": minute + 10}}, 14)
        page.wait_for_timeout(100)
        assert "25,013.00" in page.inner_text("#signalsNow")
        page.screenshot(path=folder / "live.png")
        with page.expect_download() as output:
            page.click("#snapshot")
        report = json.loads(output.value.path().read_text())
        assert len(report["calls"]) == 8 and report["source"] == provider
        with page.expect_download() as output:
            page.click("#fillsExport")
        assert "NSE:NIFTY26JAN25000CE" in output.value.path().read_text()
        page.select_option("#signalFilter", symbols[1])
        assert page.locator(".signalNow b").all_inner_texts() == ["Down"]
        page.select_option("#signalFilter", "")
        push(
            "heartbeat", {"feed": "Waiting for exchange ticks", "marketOpen": True}, 25
        )
        page.wait_for_selector(".signalNow b", state="detached")
        assert "fresh tick" in page.inner_text("#signalsNow")
        assert "25,013.00" in page.inner_text("#signalsNow")
        assert "Stale" in page.inner_text("#signalsNow")
        sockets[-1].close(code=4000)
        page.wait_for_selector('#labStatus:has-text("Reconnecting")')
        page.wait_for_selector(".signalNow b")
        assert len(sockets) == 2 and watches[-1]["research"]
        page.click("#pauseMonitor")
        assert "Paused" in page.inner_text("#signalsNow")
        page.wait_for_timeout(150)
        assert not watches[-1]["research"]
        send_prices(14)
        assert "Paused" in page.inner_text("#signalsNow")
        page.click("#pauseMonitor")
        page.wait_for_selector(".signalNow b")
        page.click('[data-tool="journal"]')
        page.click("#goLive")
        page.set_viewport_size({"width": 375, "height": 850})
        page.screenshot(path=folder / "live-mobile.png", full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert page.locator("#signalsNow").bounding_box()["y"] < 500
        state["expired"] = True
        page.click("#inputToggle")
        page.click("#compute")
        page.wait_for_selector("#signalsNow", state="detached")
        assert page.locator("#snapshot").is_disabled()
        assert "Reconnect" in page.inner_text("#labStatus")
        assert not errors, errors
        print(provider, "simulated monitor and journal passed", state)
    except Exception:
        print(errors, page.inner_text("body")[:1200])
        raise
    finally:
        browser.close()
