"""Deterministic exchange clock, synthetic bars and an allowlist of broker reads."""

import math
import subprocess
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from . import feed, fyers, signals, tests
from .models import ExecutionDay, Grant, IndexCall, Order


class IndexMonitor(TestCase):
    post = tests.Hosted.post
    connect = tests.Hosted.connect

    def setUp(self):
        tests.Hosted.setUp(self)
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = self.connect("account1")
        self.grant = Grant.objects.get()
        self.start = datetime(2026, 1, 14, 11, 0, 5, tzinfo=fyers.IST)
        self.minute = int(self.start.timestamp()) - 5
        self.clock = self.enterContext(
            patch.object(fyers, "now", return_value=self.start)
        )
        self.enterContext(patch.dict("desk.broker_reads._budgets", {}, clear=True))
        self.enterContext(
            patch(
                "desk.broker_reads._clock",
                side_effect=lambda: self.clock.return_value.timestamp(),
            )
        )
        self.fills = []
        self.missing = set()
        self.read = self.enterContext(
            patch("requests.request", side_effect=self.broker)
        )
        self.stream = self.enterContext(
            patch.object(feed, "snapshot", side_effect=self.feed)
        )
        self.tick_age = 1

    def feed(self, grant, auth):
        ts = int(self.clock.return_value.timestamp())
        return {
            s: {
                "stamp": ts - self.tick_age,
                "price": self.price(s, (ts - self.minute) // 60 - 1),
            }
            for s in fyers.INDEXES
        }, "Streaming"

    @staticmethod
    def price(symbol, i):
        return (
            25000 + 2 * i if symbol == fyers.INDEXES[0] else 55000 - 3 * i
        ) + math.sin(i / 4)

    def broker(self, method, url, params=None, **kwargs):
        self.assertEqual(method, "GET")
        self.assertIsNone(kwargs["json"])
        if url == fyers.HOST + "/data/history":
            self.assertEqual(params["resolution"], "1")
            s = params["symbol"]
            self.assertIn(s, fyers.INDEXES)
            # Includes incomplete and future bars to catch accidental lookahead.
            data = {
                "candles": [
                    [self.minute + i * 60, 0, 0, 0, self.price(s, i), 0]
                    for i in range(-105, 31)
                    if i not in self.missing
                ]
            }
        else:
            self.assertEqual(url, fyers.HOST + "/api/v3/tradebook")
            data = {"tradeBook": self.fills}
        return Mock(status_code=200, json=lambda: {"s": "ok", **data})

    def poll(self, client=None):
        response = self.post(client or self.user, "signals", {})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertNotIn("dummy-for", response.content.decode())
        return response.json()

    def test_report_recovers_after_history_and_book_rate_limits(self):
        self.read.side_effect = [
            Mock(status_code=429, headers={"Retry-After": "7"}),
            Mock(status_code=429, headers={}),
        ]
        first = self.poll()
        self.assertEqual(first["retry"], {"data": 7, "account": 5})
        self.assertEqual(first["calls"], [])
        self.assertTrue(all(i["tick"] for i in first["indices"]))
        self.assertIn("rate limited", first["trades"]["error"])
        self.clock.return_value += timedelta(seconds=4)
        self.assertEqual(self.poll()["retry"], {"data": 3, "account": 1})
        self.assertEqual(self.read.call_count, 2)
        self.read.side_effect = self.broker
        self.clock.return_value += timedelta(seconds=3)
        recovered = self.poll()
        self.assertEqual(recovered["retry"], {})
        self.assertFalse(recovered["trades"]["error"])
        self.assertEqual(len(recovered["calls"]), 2)
        self.assertEqual(self.read.call_count, 5)
        self.assertFalse(Order.objects.exists())

    def test_forward_only_once_and_score(self):
        first = self.poll()
        self.assertEqual([i["samples"] for i in first["indices"]], [80, 80])
        self.assertEqual({r["direction"] for r in first["calls"]}, {"Up", "Down"})
        self.assertTrue(all(r["close"] is None for r in first["calls"]))
        self.assertTrue(all(i["stats"]["accuracy"] is None for i in first["indices"]))
        self.assertEqual(self.poll()["calls"], first["calls"])
        self.assertEqual(self.read.call_count, 3)
        self.clock.return_value = self.start + timedelta(minutes=5)
        again = self.poll()
        self.assertEqual(IndexCall.objects.count(), 4)
        for index in again["indices"]:
            stats = index["stats"]
            self.assertEqual(
                (stats["hits"], stats["pending"], stats["scored"]), (1, 1, 1)
            )
            self.assertEqual(stats["accuracy"], 1)
            self.assertGreater(stats["points"], 0)
        for r in again["calls"][2:]:
            self.assertEqual(r["close"], self.price(r["symbol"], 4))
            self.assertEqual(r["state"], "Hit")
        self.assertFalse(Order.objects.exists())

    def test_exact_close_only_gap_recovery_and_no_revisions(self):
        self.poll()
        self.clock.return_value = self.start + timedelta(minutes=6)
        self.missing = {4}
        late = self.poll()
        self.assertEqual([r["state"] for r in late["calls"]], ["Awaiting close"] * 2)
        self.missing.clear()
        self.clock.return_value += timedelta(minutes=1)
        self.poll()
        r = IndexCall.objects.filter(minute=self.minute).first()
        self.assertEqual(r.close, self.price(r.symbol, 4))
        signals.reconcile(
            r.owner, r.symbol, {self.minute + 240: 1.0}, self.minute + 600
        )
        r.refresh_from_db()
        self.assertEqual(r.close, self.price(r.symbol, 4))

    def test_stale_late_and_closed_block_calls(self):
        self.tick_age = 11
        self.assertFalse(self.poll()["calls"])
        self.tick_age = 0
        self.clock.return_value = self.start + timedelta(seconds=28)
        self.assertFalse(self.poll()["calls"])
        self.stream.reset_mock()
        self.clock.return_value = self.start.replace(hour=16)
        result = self.poll()
        self.assertFalse(result["marketOpen"])
        self.stream.assert_not_called()
        self.assertFalse(result["calls"])
        self.assertFalse(Order.objects.exists())

    def test_one_second_marks_do_not_request_data_or_log_decisions(self):
        self.client.get("/")
        self.assertEqual(self.post(self.client, "index-ticks", {}).status_code, 401)
        self.assertEqual(
            self.post(self.user, "index-ticks", {"side": 1}).status_code, 400
        )
        other = self.connect("other-user")
        marks = {}
        stream = SimpleNamespace(
            ticks=marks, expires=self.minute + 3600, stopped=Mock(is_set=lambda: False)
        )
        with patch.dict(feed._FEEDS, {self.grant.key: stream}):
            for second in range(65):
                self.clock.return_value = self.start + timedelta(seconds=second)
                stamp = int(self.clock.return_value.timestamp())
                marks[fyers.INDEXES[0]] = {"stamp": stamp, "price": 25000 + second}
                marks[fyers.INDEXES[1]] = {"stamp": stamp - 11, "price": 55000}
                response = self.post(self.user, "index-ticks", {})
                self.assertEqual(response.status_code, 200)
                self.assertLess(len(response.content), 300)
                self.assertEqual(
                    response.json()["ticks"],
                    {fyers.INDEXES[0]: marks[fyers.INDEXES[0]]},
                )
            self.assertEqual(self.post(other, "index-ticks", {}).json()["ticks"], {})
            self.clock.return_value = self.start.replace(hour=16)
            self.assertFalse(
                self.post(self.user, "index-ticks", {}).json()["marketOpen"]
            )
        self.read.assert_not_called()
        self.stream.assert_not_called()
        self.assertFalse(IndexCall.objects.exists())
        self.assertFalse(ExecutionDay.objects.exists())
        self.assertFalse(Order.objects.exists())

    def test_flat_and_miss(self):
        symbol = fyers.INDEXES[0]
        tick = {"stamp": self.minute, "price": 100}
        signals.decision(
            self.grant,
            symbol,
            tick,
            {"reference": 100, "expected": 0.00002, "regime": "Sideways"},
            self.start,
        )
        tick["stamp"] += 60
        signals.decision(
            self.grant,
            symbol,
            tick,
            {"reference": 100, "expected": -0.001, "regime": "Downtrend"},
            self.start + timedelta(minutes=1),
        )
        self.clock.return_value = self.start + timedelta(minutes=7)
        self.tick_age = 12
        data = self.poll()
        self.assertEqual([r["state"] for r in data["calls"]], ["Miss", "Flat"])
        self.assertEqual(data["indices"][0]["stats"]["scored"], 1)
        self.assertEqual(data["indices"][0]["stats"]["accuracy"], 0)

    def test_isolation_disconnect_and_method(self):
        self.assertEqual(self.user.get("/api/signals").status_code, 405)
        self.client.get("/")
        self.assertEqual(self.post(self.client, "signals", {}).status_code, 401)
        self.assertEqual(
            self.user.post(
                "/api/signals", "{}", content_type="application/json"
            ).status_code,
            403,
        )
        self.assertEqual(
            self.post(
                self.user, "signals", {"symbol": "NSE:OTHER", "side": 1}
            ).status_code,
            400,
        )
        self.stream.assert_not_called()
        self.read.assert_not_called()
        self.poll()
        second = self.connect("account2")
        self.tick_age = 30
        self.assertFalse(self.poll(second)["calls"])
        self.assertEqual(ExecutionDay.objects.count(), 2)
        with patch.object(feed, "disconnect") as stop:
            self.post(self.user, "logout", {})
            stop.assert_called_once_with(self.grant.key)
        self.assertEqual(self.post(self.user, "signals", {}).status_code, 401)
        self.assertFalse(Order.objects.exists())

    def test_partial_fills_fifo_and_denied_tradebook(self):
        self.poll()
        Order.objects.create(
            key="local",
            owner=self.grant.owner,
            session=self.grant.key,
            tag="synthetic",
            broker_id="broker-order",
            state="submitted",
            sent=self.start,
            body={"price": 101},
        )
        self.clock.return_value += timedelta(minutes=1)
        fill = {
            "symbol": "NSE:NIFTY26JAN25000CE",
            "productType": "INTRADAY",
            "side": 1,
            "orderDateTime": "14-01-2026 11:00:09",
            "tradeNumber": "exchange-id",
            "tradePrice": 100,
            "orderNumber": "broker-order",
            "tradedQty": 3,
            "row": 1,
        }
        self.fills = [
            fill,
            fill,
            {**fill, "tradeNumber": "part2", "row": 2, "tradePrice": 102},
            {
                **fill,
                "tradeNumber": "part3",
                "row": 3,
                "side": -1,
                "tradePrice": 105,
                "tradedQty": 4,
                "orderNumber": "other",
            },
            {**fill, "symbol": "NSE:OTHER-EQ", "tradedQty": 0},
        ]
        result = self.poll()["trades"]
        self.assertNotIn("broker-order", str(result))
        self.assertNotIn("NIFTY", ExecutionDay.objects.get().sealed)
        self.assertEqual(result["skipped"], 1)
        a, b, c = result["rows"]
        self.assertAlmostEqual(a["slippageBp"], -10000 / 101)
        self.assertEqual(b["context"], "Up")
        self.assertEqual((c["realized"], c["balance"], c["matchedQty"]), (18, 2, 4))
        self.assertIsNone(c["slippageBp"])
        cache.clear()
        self.clock.return_value += timedelta(minutes=1)
        self.read.side_effect = lambda method, url, **kw: (
            Mock(status_code=403)
            if url.endswith("tradebook")
            else self.broker(method, url, **kw)
        )
        saved = self.poll()["trades"]
        self.assertTrue(saved["error"])
        self.assertEqual(saved["rows"], result["rows"])
        self.assertEqual(Order.objects.get().state, "submitted")

    def test_latest_session_close_and_no_overnight_call(self):
        self.clock.return_value = self.start.replace(hour=15, minute=25)
        self.minute = int(self.clock.return_value.timestamp()) - 5
        self.assertEqual(len(self.poll()["calls"]), 2)
        self.clock.return_value += timedelta(minutes=1)
        self.assertEqual(len(self.poll()["calls"]), 2)
        self.clock.return_value += timedelta(minutes=4)
        closed = self.poll()
        self.assertFalse(closed["marketOpen"])
        self.assertEqual([r["state"] for r in closed["calls"]], ["Hit", "Hit"])

    def test_no_feed_or_history_has_no_synthetic_signals(self):
        self.stream.side_effect = lambda *_: ({}, "Offline")
        self.assertFalse(self.poll()["calls"])
        self.stream.side_effect = self.feed
        self.read.side_effect = OSError("Broker unreachable")
        self.clock.return_value += timedelta(minutes=1)
        response = self.poll()
        self.assertFalse(response["calls"])
        self.assertEqual(response["indices"][0]["status"], "History unavailable")
        self.assertFalse(Order.objects.exists())


class SocketBridge(SimpleTestCase):
    def test_real_sdk_callbacks_in_isolated_worker_without_network(self):
        if not feed.interpreter().is_file():
            self.skipTest("Install requirements-feed.txt in .venv-feed for this check")
        # Preserve the installed SDK's actual constructor, callbacks and subprocess pipes.
        # Substitute the transport methods before the worker starts. Block all socket I/O.
        fake_transport = """
import runpy, sys, time
def offline(event,args):
    if event in ('socket.connect','socket.getaddrinfo'):
        raise AssertionError("Unexpected network access")
sys.addaudithook(offline)
from fyers_apiv3.FyersWebsocket.data_ws import FyersDataSocket
def subscribe(self,symbols,data_type):
    assert data_type=='SymbolUpdate' and not self.lite and not self.write_to_file
    assert self._FyersDataSocket__access_token=='demo:mock-grant'
    now=int(time.time())
    self.On_message({'type':'sub','s':'ok'})
    for i,symbol in enumerate(symbols):
        for delta,price in [(0,25123+i),(-1,2),(60,4),(0,float('nan'))]:
            self.On_message({'symbol':symbol,'ltp':price,'exch_feed_time':now+delta})
    self.On_message({'symbol':'NSE:Other','ltp':4,'exch_feed_time':now})
FyersDataSocket.subscribe=subscribe
FyersDataSocket.unsubscribe=lambda *a,**kw: None
FyersDataSocket.connect=FyersDataSocket.on_open
runpy.run_path(sys.argv[1],run_name='__main__')
"""
        launch = subprocess.Popen

        def transport(args, **kwargs):
            self.assertNotIn("mock-grant", str(args))
            self.assertNotIn("FYERS_APP_SECRET", kwargs["env"])
            return launch([*args[:-1], "-c", fake_transport, args[-1]], **kwargs)

        grant = SimpleNamespace(
            key="test-socket", expires=timezone.now() + timedelta(minutes=1)
        )
        auth = {"id": "demo", "token": "mock-grant"}
        self.addCleanup(feed.disconnect, grant.key)
        with patch.object(feed.subprocess, "Popen", side_effect=transport):
            feed.snapshot(grant, auth)
            stream = feed._FEEDS[grant.key]
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and not stream.stopped.wait(0.05):
                if len(stream.ticks) == 2:
                    break
            self.assertEqual(
                {s: t["price"] for s, t in stream.ticks.items()},
                dict(zip(fyers.INDEXES, [25123, 25124])),
            )
            extra = "NSE:TEST-EQ"
            feed.snapshot(grant, auth, (*fyers.INDEXES, extra))
            deadline = time.monotonic() + 3
            while extra not in stream.ticks and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIn(extra, stream.ticks)
            feed.snapshot(grant, auth, fyers.INDEXES)
            self.assertNotIn(extra, stream.ticks)
            self.assertIs(feed._FEEDS[grant.key], stream)
            feed.disconnect(grant.key)
            stream.process.wait(timeout=5)
            self.assertFalse(stream.reaper.is_alive())
            self.assertNotIn(grant.key, feed._FEEDS)
