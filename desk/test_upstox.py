"""Offline Upstox adapter, transport and account boundary tests."""

import json
import time
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

import pyotp
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from . import broker_reads, feed, fyers, signals, tests, upstox, upstox_feed

AUTH = {"provider": "Upstox", "owner": "fixture", "token": "synthetic"}
NIFTY, BANK = fyers.INDEXES


class UpstoxSession(TestCase):
    post = tests.Hosted.post

    def test_sign_in_and_deny_every_order_path(self):
        tests.Hosted.setUp(self)
        self.enterContext(
            patch.dict(
                "os.environ",
                UPSTOX_CLIENT_ID=' "sample-key-7464"\n',
                UPSTOX_CLIENT_SECRET=' "secret"\n',
                UPSTOX_OWNER_ID=' "test123"\n',
                FYERS_MODE="off",
            )
        )
        c = self.client
        page = c.get("/")
        self.assertContains(page, "7464")
        self.assertNotContains(page, "sample-key")
        self.assertTrue(c.get("/api/status").json()["upstox"])
        target = urlsplit(self.post(c, "login", {"broker": "Upstox"}).json()["url"])
        self.assertEqual(target.hostname, "api.upstox.com")
        args = parse_qs(target.query)
        self.assertEqual(args["client_id"], ["sample-key-7464"])
        self.assertContains(page, 'value="' + args["redirect_uri"][0] + '"')
        with patch(
            "requests.post",
            return_value=Mock(
                status_code=200,
                json=lambda: {"user_id": "test123", "access_token": "example-token"},
            ),
        ) as exchange:
            self.assertEqual(
                c.get(
                    "/oauth/callback", {"code": "sample", "state": args["state"][0]}
                ).url,
                "/",
            )
        self.assertEqual(
            exchange.call_args.kwargs["data"]["redirect_uri"], args["redirect_uri"][0]
        )
        self.assertEqual(exchange.call_args.kwargs["data"]["client_secret"], "secret")
        self.assertEqual(
            exchange.call_args.kwargs["headers"]["Accept"], "application/json"
        )
        c.get("/")
        status = c.get("/api/status").json()
        self.assertTrue(status["connected"])
        self.assertEqual(status["broker"], "Upstox")
        self.assertIsNone(status["policy"])
        self.assertNotIn("example-token", str(status))
        for path in ("arm", "preview", "send", "cancel"):
            self.assertEqual(
                self.post(c, path, {}).json()["error"], "Upstox is read-only."
            )
        self.post(c, "logout", {})
        self.assertFalse(c.get("/api/status").json()["connected"])

    def test_exchange_logs_safe_reason_without_secrets(self):
        app = {"id": "key-id", "secret": "top-secret", "owner": "OWNER1"}
        with (
            patch(
                "requests.post",
                return_value=Mock(
                    status_code=401,
                    json=lambda: {
                        "errors": [{"errorCode": "UDAPI100068", "message": "top-secret"}]
                    },
                ),
            ),
            self.assertLogs("desk.audit", level="WARNING") as logs,
        ):
            with self.assertRaises(upstox.Refused):
                upstox.exchange(app, "auth-code")
        output = "\n".join(logs.output)
        self.assertIn("upstox_token_denied status=401 code=UDAPI100068", output)
        self.assertNotIn("top-secret", output)
        self.assertNotIn("auth-code", output)
        with (
            patch(
                "requests.post",
                return_value=Mock(
                    status_code=200,
                    json=lambda: {"user_id": "OTHER", "access_token": "tok-secret"},
                ),
            ),
            self.assertLogs("desk.audit", level="WARNING") as logs,
        ):
            with self.assertRaises(upstox.Refused):
                upstox.exchange(app, "auth-code")
        output = "\n".join(logs.output)
        self.assertIn("upstox_owner_mismatch", output)
        self.assertNotIn("OTHER", output)
        self.assertNotIn("tok-secret", output)

    def test_analytics_token_is_owner_gated_and_market_data_only(self):
        tests.Hosted.setUp(self)
        seed = pyotp.random_base32()
        user = get_user_model().objects.create_superuser(
            "owner", password="testing-only-very-long"
        )
        self.enterContext(
            patch.dict(
                "os.environ",
                UPSTOX_ANALYTICS_TOKEN=' "ana-secret-token"\n',
                UPSTOX_OWNER_ID=' "U123"\n',
                OWNER_TOTP_SECRET=seed,
                FYERS_MODE="off",
            )
        )
        c = self.client
        page = c.get("/")
        self.assertContains(page, 'id="upstoxAnalytics"')
        self.assertNotContains(page, "ana-secret-token")
        status = c.get("/api/status").json()
        self.assertTrue(status["upstoxAnalytics"])
        self.assertFalse(status["connected"])
        payload = {
            "username": user.username,
            "password": "testing-only-very-long",
            "otp": "000000",
        }
        self.assertEqual(self.post(c, "upstox-analytics", payload).status_code, 403)
        payload["otp"] = pyotp.TOTP(seed).now()
        with self.assertLogs("desk.audit", level="INFO") as logs:
            res = self.post(c, "upstox-analytics", payload)
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("ana-secret-token", "\n".join(logs.output))
        status = c.get("/api/status").json()
        self.assertTrue(status["connected"])
        self.assertEqual(status["broker"], "Upstox")
        self.assertEqual(status["upstoxMode"], "analytics")
        self.assertEqual(status["suffix"], "123")
        self.assertNotIn("ana-secret-token", str(status))
        with patch("requests.get") as http:
            for path in ("orders", "positions", "holdings"):
                body = c.get("/api/" + path).json()
                self.assertEqual(body["rows"], [])
                self.assertIn("static IP", body["disabled"])
            book = signals.trade_book(
                None,
                {"provider": "Upstox", "mode": "analytics", "token": "ana-secret-token"},
                fyers.now(),
            )
            self.assertEqual(book["rows"], [])
            self.assertIn("skipped", book["error"].lower())
            http.assert_not_called()
        for path in ("arm", "preview", "send", "cancel"):
            self.assertEqual(
                self.post(c, path, {}).json()["error"], "Upstox is read-only."
            )
        with self.assertRaises(upstox.Refused):
            upstox.portfolio({"mode": "analytics"}, "holdings")
        with self.assertRaises(upstox.Refused):
            upstox.trades({"mode": "analytics"})
        self.post(c, "logout", {})
        self.assertFalse(c.get("/api/status").json()["connected"])

    def test_analytics_token_requires_totp_secret(self):
        tests.Hosted.setUp(self)
        with patch.dict(
            "os.environ",
            {"UPSTOX_ANALYTICS_TOKEN": "ana-secret-token", "OWNER_TOTP_SECRET": ""},
        ):
            c = self.client
            page = c.get("/")
            self.assertNotContains(page, 'id="upstoxAnalytics"')
            self.assertFalse(c.get("/api/status").json()["upstoxAnalytics"])
            self.assertEqual(
                self.post(
                    c,
                    "upstox-analytics",
                    {"username": "x", "password": "y", "otp": "123456"},
                ).status_code,
                403,
            )


class UpstoxReads(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.enterContext(patch.dict(broker_reads._budgets, {}, clear=True))

    def test_quote_depth_and_backoff(self):
        token = upstox.key(NIFTY)
        q = {
            "instrument_token": token,
            "ohlc": {"close": 99},
            "last_price": 100,
            "depth": {"buy": [{"price": 99, "quantity": 5}], "sell": []},
        }
        with patch(
            "requests.get",
            side_effect=[
                Mock(
                    status_code=200,
                    json=lambda: {"status": "success", "data": {"key": q}},
                ),
                Mock(status_code=429, headers={"Retry-After": "10"}),
            ],
        ) as http:
            self.assertEqual(
                upstox.quotes(AUTH, [NIFTY])["quotes"][NIFTY]["price"], 100
            )
            self.assertEqual(upstox.depth(AUTH, {"symbol": NIFTY})["bid"], [[99, 5]])
            self.assertEqual(http.call_count, 1)
            for path in ("orders", "holdings"):
                with self.assertRaises(broker_reads.Throttled):
                    upstox.portfolio(AUTH, path)
            self.assertEqual(http.call_count, 2)
            self.assertIn("upstox", broker_reads.delays(AUTH))

    def test_null_quote_fields_and_http_error_logging(self):
        token = upstox.key(NIFTY)
        with patch(
            "requests.get",
            return_value=Mock(
                status_code=200,
                json=lambda: {
                    "status": "success",
                    "data": {
                        "idx": {
                            "instrument_token": token,
                            "ohlc": None,
                            "last_price": 24000,
                            "depth": None,
                        },
                        "empty": {
                            "instrument_token": "OTHER",
                            "ohlc": None,
                            "last_price": None,
                        },
                    },
                },
            ),
        ):
            q = upstox.quotes(AUTH, [NIFTY])["quotes"][NIFTY]
            self.assertEqual(q["price"], 24000)
            self.assertIsNone(q["change"])
            d = upstox.depth(AUTH, {"symbol": NIFTY})
            self.assertEqual((d["bid"], d["ask"]), ([], []))
        cache.clear()
        with (
            patch(
                "requests.get",
                return_value=Mock(
                    status_code=403,
                    headers={},
                    json=lambda: {
                        "errors": [{"errorCode": "UDAPI100050", "message": "secret"}]
                    },
                ),
            ),
            self.assertLogs("desk.audit", level="WARNING") as logs,
        ):
            with self.assertRaises(upstox.Refused):
                upstox.get(AUTH, "/v2/market-quote/quotes")
        output = "\n".join(logs.output)
        self.assertIn("upstox_http_denied status=403 code=UDAPI100050", output)
        self.assertNotIn("secret", output)

    def test_half_hour_limit(self):
        with (
            patch.dict(broker_reads.LIMITS, upstox=(2, 3, 4)),
            patch.object(broker_reads, "_clock") as clock,
        ):
            clock.return_value = 0
            b = broker_reads.Budget()
            for t in (0, 1, 2, 61):
                clock.return_value = t
                b.reserve("upstox")
            clock.return_value = 100
            with self.assertRaises(broker_reads.Throttled) as err:
                b.reserve("upstox")
            self.assertEqual(err.exception.seconds, 1700)
            clock.return_value = 1800
            b.reserve("upstox")

    def test_history_stitches_closed_sessions_and_intraday_once(self):
        now = datetime(2026, 1, 14, 11, 0, 5, tzinfo=fyers.IST)

        def candle(t):
            return [t.isoformat(), 100, 105, 98, 103, 0, 0]

        def reply(rows):
            return Mock(
                status_code=200,
                json=lambda: {"status": "success", "data": {"candles": rows}},
            )

        previous = candle(now - timedelta(days=1))
        latest = candle(now - timedelta(minutes=1))
        with (
            patch.object(fyers, "now", return_value=now),
            patch(
                "requests.get",
                side_effect=[reply([previous]), reply([latest, previous])],
            ) as http,
        ):
            bars = upstox.history(AUTH, NIFTY, "1", 7)
            self.assertEqual(len(bars), 2)
            self.assertLess(bars[0][0], bars[1][0])
            self.assertEqual(upstox.history(AUTH, NIFTY, "1", 7), bars)
            self.assertEqual(http.call_count, 2)
            self.assertIn(
                "/intraday/NSE_INDEX%7CNifty%2050/minutes/1", http.call_args.args[0]
            )

    def test_upstox_execution_mapping(self):
        fill = {
            "exchange": "NSE_FO",
            "trading_symbol": "BANKNIFTY 54000 CE 27 JAN 26",
            "exchange_timestamp": "2026-01-14 11:00:01",
            "average_price": 101,
            "quantity": 30,
            "transaction_type": "SELL",
            "order_id": "order",
            "trade_id": "fill",
            "product": "I",
        }
        with patch.object(upstox, "get", return_value=([fill], None)):
            mapped = upstox.trades(AUTH)[0]
        self.assertEqual(mapped["side"], -1)
        self.assertEqual(mapped["symbol"], "NSE:BANKNIFTY54000CE27JAN26")
        self.assertEqual(mapped["tradeNumber"], "fill")

    def test_wire_tick_and_age(self):
        frame = upstox_feed.Response()
        p = frame.feeds.add(key=upstox.key(NIFTY)).value.ltpc
        p.ltp = 25001.5
        p.ltt = 100000
        raw = frame.SerializeToString()
        names = {upstox.key(NIFTY): NIFTY}
        self.assertEqual(
            list(upstox_feed.updates(raw, names, 101)),
            [(NIFTY, {"price": 25001.5, "stamp": 100})],
        )
        self.assertEqual(list(upstox_feed.updates(raw, names, 111)), [])

    def test_one_connection_changes_only_deltas(self):
        grant = SimpleNamespace(
            key="test-upstox", expires=timezone.now() + timedelta(minutes=1)
        )
        done = Event()
        ws = MagicMock()

        def frames():
            done.wait(6)
            yield b""

        ws.__iter__.side_effect = frames
        ws.__enter__.return_value = ws
        self.enterContext(
            patch.object(
                upstox,
                "get",
                return_value=(
                    {"authorized_redirect_uri": "wss://feed.upstox.com/example"},
                    None,
                ),
            )
        )
        connection = self.enterContext(
            patch.object(upstox_feed, "connect", return_value=ws)
        )

        def wait(count):
            until = time.monotonic() + 3
            while ws.send.call_count < count and time.monotonic() < until:
                time.sleep(0.01)
            self.assertEqual(ws.send.call_count, count)

        try:
            feed.snapshot(grant, AUTH, (NIFTY,))
            wait(1)
            feed.snapshot(grant, AUTH, (NIFTY, BANK))
            wait(2)
            feed.snapshot(grant, AUTH, (NIFTY, BANK))
            feed.snapshot(grant, AUTH, (BANK,))
            wait(3)
            self.assertEqual(connection.call_count, 1)
            frames_sent = [json.loads(x.args[0]) for x in ws.send.call_args_list]
            self.assertEqual(
                [(f["method"], f["data"]["instrumentKeys"]) for f in frames_sent],
                [
                    ("sub", [upstox.key(NIFTY)]),
                    ("sub", [upstox.key(BANK)]),
                    ("unsub", [upstox.key(NIFTY)]),
                ],
            )
            self.assertTrue(all(f["data"]["mode"] == "ltpc" for f in frames_sent))
        finally:
            done.set()
            feed.disconnect(grant.key)
