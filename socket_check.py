"""Loopback Chrome → Uvicorn → Channels check with temporary sessions and synthetic FYERS data."""

import math
import os
import socket
import tempfile
import threading
import time
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import sync_playwright


def check():
    with ExitStack() as stack:
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="dd-check-"))
        # Run only as a standalone synthetic server, with no credentials inherited.
        os.environ.pop("RENDER", None)
        os.environ.update(
            DESK_DEV="1",
            DESK_DEV_PORT=str(port),
            DJANGO_SETTINGS_MODULE="desk.settings",
            FYERS_MODE="partner",
            FYERS_CLIENT_ID="fixture-id",
            FYERS_APP_SECRET="fixture-secret",
            DJANGO_SECRET_KEY="x" * 48,
            BROKER_ENCRYPTION_KEY="y" * 48,
            LIVE_TRADING="disabled",
        )
        from desk import settings

        settings.DATABASES["default"]["NAME"] = Path(directory) / "test.sqlite3"
        import django

        django.setup()
        from django.contrib.sessions.backends.db import SessionStore
        from django.core.management import call_command
        from django.db import connections
        from django.utils import timezone

        from desk import feed, fyers, views
        from desk.asgi import application
        from desk.models import Grant, IndexCall, Order
        from desk.security import sealed

        call_command("migrate", interactive=False, verbosity=0)
        stack.callback(connections.close_all)
        key = "synthetic"
        owner = "owner"
        Grant.objects.create(
            key=key,
            owner=owner,
            revision=views.broker_app()[1],
            expires=timezone.now() + timedelta(minutes=5),
            sealed=sealed(
                {"id": "fixture-id", "suffix": "123", "token": "offline"}, key + owner
            ),
        )
        session = SessionStore()
        session["connection"] = key
        session.create()
        start = datetime(2026, 1, 14, 11, 0, 6, tzinfo=fyers.IST)
        stamp = int(start.timestamp())
        first = stamp - 6
        symbol = "NSE:TEST-EQ"
        items = [
            {
                "symbol": s,
                "kind": "INDEX" if i else "CASH",
                "ticker": "TEST",
                "name": s,
                "lot": 1,
                "tick": 0.05,
                "venue": "NSE",
            }
            for i, s in enumerate([symbol, *fyers.INDEXES])
        ]
        prices = {symbol: 100, fyers.INDEXES[0]: 25000, fyers.INDEXES[1]: 55000}
        marks = {s: {"price": p, "stamp": stamp} for s, p in prices.items()}

        def call(path, auth, params=None):
            if path == "/api/v3/tradebook":
                return {"tradeBook": []}
            if path == "/data/history":
                s = params["symbol"]
                return {
                    "candles": [
                        [
                            first + i * 60,
                            0,
                            0,
                            0,
                            prices[s]
                            + (i + 1) * (2 if s == fyers.INDEXES[0] else -3)
                            + math.sin((i + 1) / 4),
                            0,
                        ]
                        for i in range(-105, 0)
                    ]
                }
            raise AssertionError("Unexpected broker endpoint " + path)

        def stub(fn, **kwargs):
            return stack.enter_context(patch.object(fyers, fn, **kwargs))

        for path in ["requests.request", "requests.get", "desk.feed.Stream"]:
            stack.enter_context(
                patch(
                    path, side_effect=AssertionError("No broker traffic in this test")
                )
            )
        stack.enter_context(
            patch.object(
                feed, "snapshot", side_effect=lambda *args: (marks.copy(), "Streaming")
            )
        )
        stub("now", return_value=start)
        stub("stocks", return_value=items)
        stub("lookup", side_effect=lambda s: next(i for i in items if i["symbol"] == s))
        stub("call", side_effect=call)
        stub(
            "quotes",
            return_value={
                "quotes": {
                    s: {"price": p, "change": 0, "pct": 0} for s, p in prices.items()
                },
                "received": timezone.now().isoformat(),
            },
        )
        stub(
            "candles",
            return_value=[
                [first - i * 60, 100, 101, 99, 100, 10] for i in range(95, 0, -1)
            ],
        )
        stub("depth", return_value={"bid": [], "ask": [], "stamp": stamp})
        server = uvicorn.Server(
            uvicorn.Config(
                application,
                ws="websockets-sansio",
                ws_max_size=4096,
                lifespan="off",
                proxy_headers=False,
                access_log=False,
                log_level="error",
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(timeout=7)

        stack.callback(stop)
        deadline = time.monotonic() + 8
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        with ExitStack() as ui:
            p = ui.enter_context(sync_playwright())
            browser = p.chromium.launch(channel="chrome", headless=True)
            ui.callback(browser.close)
            page = browser.new_page()
            page.set_default_timeout(8000)
            errors = []
            page.on(
                "response",
                lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None,
            )
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on(
                "request",
                lambda req: (
                    errors.append(req.url)
                    if req.url.endswith(
                        (
                            "/api/index-ticks",
                            "/api/signals",
                            "/api/send",
                            "/api/preview",
                            "/api/cancel",
                        )
                    )
                    else None
                ),
            )
            page.context.add_cookies(
                [
                    {
                        "name": settings.SESSION_COOKIE_NAME,
                        "value": session.session_key,
                        "url": settings.ORIGIN,
                    }
                ]
            )
            page.goto(settings.ORIGIN)

            def emit(s, price):
                tick = marks[s] = {"price": price, "stamp": stamp}
                feed._LISTENERS[key](s, tick)

            page.wait_for_selector('#feed:has-text("WebSocket")')
            page.wait_for_selector("#review:enabled")
            page.wait_for_timeout(400)
            chart = page.locator("canvas").first
            original = chart.evaluate("c=>c.toDataURL()")
            emit(symbol, 101)
            page.wait_for_selector('#spot:has-text("101.00")')
            assert original != chart.evaluate("c=>c.toDataURL()")
            page.click("#review")
            page.click("#submit")
            page.click('[data-view="positions"]')
            page.wait_for_selector('#records:has-text("Paper")')
            emit(symbol, 104)
            page.wait_for_selector('#records td:text-is("3.00")')
            page.click('[data-view="research"]')
            page.click('[data-tool="signals"]')
            page.wait_for_selector(".signalNow b")
            assert page.locator(".signalNow b").all_inner_texts() == ["Up", "Down"]
            emit(fyers.INDEXES[0], 25012)
            page.wait_for_selector('#signalsNow:has-text("Open 12.00 pts")')
            page.wait_for_timeout(400)
        assert IndexCall.objects.count() == 2 and not Order.objects.exists()
        assert not errors, errors
        print(
            "Loopback WebSocket passed. Chart, paper P&L, signals and no broker writes."
        )


if __name__ == "__main__":
    check()
