"""No real FYERS traffic, keys or trades in this suite."""

import json
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pyotp
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from . import fyers
from .models import BrokerApp, Grant, Order


class Startup(TestCase):
    @override_settings(DEV=False, SECURE_SSL_REDIRECT=True, DOMAIN="testserver")
    def test_render_probe_needs_no_redirect_session_or_database(self):
        with self.assertNumQueries(0):
            response = self.client.get("/readyz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        self.assertFalse(response.cookies)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.get("/").status_code, 301)

    def test_database_probe_still_checks_connectivity(self):
        with self.assertNumQueries(1):
            self.assertEqual(self.client.get("/healthz").json(), {"ok": True})

    def test_navigation_worker_served_at_root(self):
        with self.assertNumQueries(0):
            response = self.client.get("/wake.js")
            self.assertEqual(response.status_code, 200)
            self.assertIn("javascript", response["Content-Type"])
            self.assertIn(b"respondWith", b"".join(response.streaming_content))


class Hosted(TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                "os.environ",
                {
                    "FYERS_CLIENT_ID": "test-client",
                    "FYERS_APP_SECRET": "sample-secret",
                    "FYERS_MODE": "partner",
                },
            )
        )
        self.enterContext(
            patch(
                "requests.request",
                side_effect=AssertionError("Unexpected broker connection"),
            )
        )
        self.enterContext(
            patch(
                "requests.get",
                side_effect=AssertionError("Unexpected instrument request"),
            )
        )
        self.client = Client(enforce_csrf_checks=True)

    def post(self, client, path, data):
        return client.post(
            "/api/" + path,
            json.dumps(data),
            content_type="application/json",
            HTTP_HOST=settings.DOMAIN,
            HTTP_ORIGIN=settings.ORIGIN,
            HTTP_X_CSRFTOKEN=client.session.get("_csrftoken", ""),
        )

    def connect(self, uid):
        c = Client(enforce_csrf_checks=True)
        self.assertEqual(c.get("/").status_code, 200)
        response = self.post(c, "login", {})
        url = response.json()["url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        self.assertNotIn("sample-secret", url)
        with patch.object(
            fyers,
            "exchange",
            return_value=({"id": "test-client", "token": "dummy-for-" + uid}, uid),
        ):
            response = c.get(
                "/oauth/callback", {"state": state, "auth_code": "example"}
            )
        self.assertEqual(response.url, "/")
        c.get("/")
        return c

    def test_auth_and_csrf(self):
        for path in (
            "instruments",
            "positions",
            "holdings",
            "orders",
            "quote",
            "search",
            "history",
            "depth",
            "options",
        ):
            self.assertEqual(self.client.get("/api/" + path).status_code, 401)
        self.client.get("/")
        self.assertEqual(
            self.client.post(
                "/api/login",
                "{}",
                content_type="application/json",
                HTTP_ORIGIN=settings.ORIGIN,
            ).status_code,
            403,
        )
        with patch.object(fyers, "exchange") as exchange:
            self.post(self.client, "login", {})
            self.client.get("/oauth/callback", {"state": "wrong", "auth_code": "x"})
            exchange.assert_not_called()
        self.assertFalse(self.client.get("/api/status").json()["connected"])

    def test_session_isolation_and_logout(self):
        a = self.connect("user111")
        b = self.connect("user222")
        self.assertNotIn("dummy-for", str(list(Grant.objects.values())))
        with patch.object(fyers, "portfolio", return_value=[]) as fetch:
            for client, uid in [(a, "user111"), (b, "user222")]:
                res = client.get("/api/positions")
                self.assertEqual(fetch.call_args.args[0]["token"], "dummy-for-" + uid)
                self.assertNotIn("dummy-for", res.content.decode())
                self.assertIn("no-store", res.headers["Cache-Control"])
        self.assertEqual(self.post(a, "logout", {}).status_code, 200)
        self.assertEqual(Grant.objects.count(), 1)
        self.assertFalse(a.get("/api/status").json()["connected"])
        self.assertTrue(b.get("/api/status").json()["connected"])

    def test_owner_setup(self):
        self.client.get("/")
        seed = pyotp.random_base32()
        user = get_user_model().objects.create_superuser(
            "owner", password="testing-only-very-long"
        )
        data = {
            "username": user.username,
            "password": "testing-only-very-long",
            "otp": "wrong",
            "id": "sample-client",
            "secret": "test-app-secret",
        }
        with patch.dict("os.environ", {"OWNER_TOTP_SECRET": seed}):
            self.assertEqual(self.post(self.client, "setup", data).status_code, 403)
            data["otp"] = pyotp.TOTP(seed).now()
            self.assertEqual(self.post(self.client, "setup", data).status_code, 200)
            self.assertNotIn(data["secret"], BrokerApp.objects.get().sealed)

    def test_personal_account_is_pinned(self):
        with patch.dict(
            "os.environ", {"FYERS_MODE": "personal", "FYERS_OWNER_ID": "user111"}
        ):
            self.assertTrue(
                self.connect("user111").get("/api/status").json()["connected"]
            )
            c = self.client
            c.get("/")
            state = parse_qs(urlsplit(self.post(c, "login", {}).json()["url"]).query)[
                "state"
            ][0]
            with patch.object(
                fyers, "exchange", return_value=({"token": "not-authorized"}, "user222")
            ):
                self.assertEqual(
                    c.get("/oauth/callback", {"state": state, "auth_code": "code"}).url,
                    "/?connection=failed",
                )

    def test_order_limits_and_ownership(self):
        a, b = self.connect("user111"), self.connect("user222")
        self.assertEqual(self.post(a, "arm", {"confirm": "LIVE"}).status_code, 403)
        self.enterContext(
            patch(
                "desk.orders.policy",
                return_value={"units": 20, "value": 2500, "orders": 4, "loss": 250},
            )
        )
        self.enterContext(
            patch.object(
                fyers,
                "lookup",
                return_value={
                    "symbol": "NSE:TEST-EQ",
                    "code": "1",
                    "lot": 1,
                    "tick": 0.05,
                    "kind": "CASH",
                },
            )
        )
        self.enterContext(
            patch.object(
                fyers, "now", return_value=datetime(2026, 12, 23, 12, tzinfo=fyers.IST)
            )
        )
        self.enterContext(patch.object(fyers, "portfolio", return_value=[]))
        quote = self.enterContext(
            patch.object(
                fyers,
                "depth",
                return_value={
                    "stamp": timezone.now().timestamp(),
                    "bid": [[99, 1]],
                    "ask": [[101, 1]],
                    "price": 100,
                },
            )
        )
        send = self.enterContext(
            patch.object(fyers, "call", return_value={"id": "id-1"})
        )
        data = {"symbol": "NSE:TEST-EQ", "qty": 1, "price": "100", "side": "BUY"}
        for c in (a, b):
            self.assertEqual(self.post(c, "arm", {"confirm": "LIVE"}).status_code, 200)
        for change in (
            {"qty": 30},
            {"qty": -1},
            {"price": "100.01"},
            {"price": 120},
            {"qty": 1.2},
        ):
            self.assertEqual(
                self.post(a, "preview", {**data, **change}).status_code, 400
            )
        order = self.post(a, "preview", data).json()
        payload = {"review": order["review"], "confirm": "SEND"}
        self.assertEqual(self.post(b, "send", payload).status_code, 409)
        quote.return_value["stamp"] = 0
        self.assertEqual(self.post(a, "send", payload).status_code, 400)
        send.assert_not_called()
        quote.return_value["stamp"] = timezone.now().timestamp()
        self.assertEqual(self.post(a, "send", payload).json()["id"], "id-1")
        self.assertEqual(self.post(a, "send", payload).status_code, 409)
        self.assertEqual(
            self.post(b, "cancel", {"id": "id-1", "confirm": "CANCEL"}).status_code, 404
        )
        self.assertEqual(send.call_count, 1)
        self.assertEqual(Order.objects.get().state, "submitted")

    def test_stocks_directory_scopes_search_and_quotes(self):
        def row(sym, name, r2, isin, ticker):
            cols = [""] * 21
            cols[0] = "1"
            cols[1] = name
            cols[2] = str(r2)
            cols[3] = "1"
            cols[4] = "0.05"
            cols[5] = isin
            cols[9] = sym
            cols[12] = "100"
            cols[13] = ticker
            cols[16] = "XX"
            return ",".join(cols)

        nse_csv = "\n".join(
            [
                row("NSE:0ABCL30-N0", "ABCL 0% 2030 SR H3", 2, "INE674K07192", "0ABCL30"),
                row("NSE:RELIANCE-EQ", "RELIANCE INDUSTRIES LTD", 0, "INE002A01018", "RELIANCE"),
                row("NSE:TATAMOTORS-EQ", "TATA MOTORS LIMITED", 0, "INE155A01022", "TATAMOTORS"),
                row("NSE:NIFTYBEES-EQ", "NIPPON INDIA ETF NIFTY BEES", 9, "INF204KB14I2", "NIFTYBEES"),
                row("NSE:NIFTY50-INDEX", "NIFTY50-INDEX", 10, "", "NIFTY50"),
            ]
        ).encode()
        bse_csv = "\n".join(
            [
                row("BSE:RELIANCE-A", "RELIANCE INDUSTRIES LTD", 0, "INE002A01018", "RELIANCE"),
                row("BSE:HOCL-T", "HINDUSTAN ORGANIC CHEMICALS LT", 0, "INE048A01011", "HOCL"),
                row("BSE:EMBASSY-IF", "Embassy Office Parks REIT", 50, "INE041025011", "EMBASSY"),
                row("BSE:001HCCL29-F", "HCCL DEBT", 50, "INE549H07123", "001HCCL29"),
                row("BSE:08ABB-B", "Nippon India Mutual Fund", 50, "INF204KB17R6", "08ABB"),
                row("BSE:GOLD1-E", "KOTAK GOLD ETF", 4, "INF174KA1HJ8", "GOLD1"),
                row("BSE:SENSEX-INDEX", "SENSEX-INDEX", 10, "", "SENSEX"),
            ]
        ).encode()

        class FakeResp:
            def __init__(self, content):
                self.content = content

            def raise_for_status(self):
                pass

        fyers._directory.clear()
        fyers._stocks.clear()
        c = self.connect("user111")

        def fake_get(url, **kwargs):
            if url.endswith("NSE_CM.csv"):
                return FakeResp(nse_csv)
            if url.endswith("BSE_CM.csv"):
                return FakeResp(bse_csv)
            raise AssertionError("Unexpected URL: " + url)

        with patch("requests.get", side_effect=fake_get):
            all_res = c.get("/api/instruments?scope=all").json()["items"]
            all_syms = [x["symbol"] for x in all_res]
            self.assertEqual(
                all_syms,
                [
                    "NSE:RELIANCE-EQ",
                    "NSE:NIFTY50-INDEX",
                    "BSE:SENSEX-INDEX",
                    "BSE:EMBASSY-IF",
                    "BSE:HOCL-T",
                    "NSE:TATAMOTORS-EQ",
                ],
            )
            self.assertNotIn("BSE:RELIANCE-A", all_syms)
            self.assertNotIn("NSE:0ABCL30-N0", all_syms)
            self.assertNotIn("BSE:001HCCL29-F", all_syms)
            self.assertNotIn("BSE:08ABB-B", all_syms)

            bse_syms = [x["symbol"] for x in c.get("/api/instruments?scope=bse").json()["items"]]
            self.assertIn("BSE:RELIANCE-A", bse_syms)
            self.assertIn("BSE:HOCL-T", bse_syms)
            self.assertNotIn("BSE:001HCCL29-F", bse_syms)

            etf_syms = [x["symbol"] for x in c.get("/api/instruments?scope=etfs").json()["items"]]
            self.assertEqual(etf_syms, ["BSE:GOLD1-E", "NSE:NIFTYBEES-EQ"])

            idx_syms = [x["symbol"] for x in c.get("/api/instruments?scope=indices").json()["items"]]
            self.assertEqual(idx_syms, ["NSE:NIFTY50-INDEX", "BSE:SENSEX-INDEX"])

            self.assertEqual(c.get("/api/instruments?scope=bad").status_code, 400)

            search_empty = [x["symbol"] for x in c.get("/api/search?segment=NSE_CM").json()["results"]]
            self.assertEqual(search_empty[-1], "NSE:0ABCL30-N0")

            search_multi = [x["symbol"] for x in c.get("/api/search?segment=NSE_CM&q=TATA+MOTOR").json()["results"]]
            self.assertEqual(search_multi, ["NSE:TATAMOTORS-EQ"])

            with patch.object(fyers, "call", return_value={"s": "ok", "d": []}) as quote_call:
                ok_empty = c.get("/api/quote?symbols=NSE:RELIANCE-EQ")
                self.assertEqual(ok_empty.status_code, 200)
                self.assertEqual(ok_empty.json()["quotes"], {})
                self.assertEqual(quote_call.call_count, 1)

            with patch.object(fyers, "lookup", return_value={"symbol": "NSE:TEST-EQ"}):
                too_many = ",".join(f"NSE:SYM{i}-EQ" for i in range(51))
                self.assertEqual(c.get("/api/quote?symbols=" + too_many).status_code, 400)
                fifty = ",".join(f"NSE:SYM{i}-EQ" for i in range(50))
                with patch.object(fyers, "call", return_value={"s": "ok", "d": []}):
                    self.assertEqual(c.get("/api/quote?symbols=" + fifty).status_code, 200)
