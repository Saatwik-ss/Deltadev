"""No real FYERS traffic, keys or trades in this suite."""

import json
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pyotp
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from . import fyers
from .models import BrokerApp, Grant, Order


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
