"""Exercise the real ASGI routing, session checks and fan-out without a broker."""

import asyncio
import json
from datetime import datetime
from unittest.mock import patch

from asgiref.testing import ApplicationCommunicator
from channels.db import database_sync_to_async
from django.conf import settings
from django.core.cache import cache
from django.test import TransactionTestCase

from . import feed, fyers, stream, tests
from .asgi import application
from .models import Grant, Order


class TerminalStream(TransactionTestCase):
    post = tests.Hosted.post
    connect = tests.Hosted.connect

    def setUp(self):
        tests.Hosted.setUp(self)
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = self.connect("clientOne")
        self.other = self.connect("clientTwo")
        self.key = self.user.session["connection"]
        self.other_key = self.other.session["connection"]
        self.scope = self.user.get("/api/status").json()["journalScope"]
        self.other_scope = self.other.get("/api/status").json()["journalScope"]
        self.now = datetime(2026, 1, 14, 11, 0, 5, tzinfo=fyers.IST)
        self.ts = int(self.now.timestamp())
        self.enterContext(patch.object(fyers, "now", return_value=self.now))
        self.upstream = self.enterContext(
            patch.object(feed, "snapshot", return_value=({}, "Waiting"))
        )
        self.contract = "NSE:TEST-EQ"
        self.enterContext(
            patch.object(fyers, "lookup", return_value={"symbol": self.contract})
        )
        self.enterContext(patch.object(fyers, "call", side_effect=self.read_only))

    def read_only(self, path, auth, params=None):
        if path == "/api/v3/tradebook":
            return {"tradeBook": []}
        self.assertEqual(path, "/data/history")
        return {"candles": []}

    async def socket(self, client=None, host=None, origin=None, allowed=True):
        headers = [
            (b"Host", (host or settings.DOMAIN).encode()),
            (b"Origin", (origin or settings.ORIGIN).encode()),
        ]
        if client:
            headers.append(
                (b"cookie", client.cookies.output(header="", sep=";").strip().encode())
            )
        ws = ApplicationCommunicator(
            application,
            {
                "type": "websocket",
                "path": "/ws/terminal",
                "scheme": "ws",
                "query_string": b"",
                "headers": headers,
                "subprotocols": [],
            },
        )
        await ws.send_input({"type": "websocket.connect"})
        event = await ws.receive_output(timeout=3)
        self.assertEqual(
            event["type"], "websocket.accept" if allowed else "websocket.close"
        )
        return ws

    async def end(self, *sockets):
        for ws in sockets:
            await ws.send_input({"type": "websocket.disconnect", "code": 1000})
            await ws.wait(timeout=3)

    async def send(self, ws, data):
        await ws.send_input({"type": "websocket.receive", "text": json.dumps(data)})

    async def watch(self, ws, research=False, symbols=(), scope=None):
        await self.send(
            ws,
            {
                "type": "watch",
                "scope": scope or self.scope,
                "research": research,
                "symbols": symbols,
            },
        )

    async def read(self, ws, kind):
        for _ in range(5):
            frame = await ws.receive_output(timeout=3)
            self.assertEqual(frame["type"], "websocket.send", frame)
            self.assertNotIn("dummy-for", frame["text"])
            self.assertNotIn(self.key, frame["text"])
            msg = json.loads(frame["text"])
            if msg["type"] == kind:
                return msg["data"]
        self.fail("Missing frame " + kind)

    async def test_origin_host_scope_and_commands(self):
        await self.end(
            await self.socket(allowed=False),
            await self.socket(
                self.user, origin="https://elsewhere.invalid", allowed=False
            ),
            await self.socket(self.user, host="invalid.example", allowed=False),
        )
        for data in (
            {"type": "send", "side": "BUY"},
            {"type": "cancel"},
            {
                "type": "watch",
                "scope": self.other_scope,
                "symbols": [],
                "research": True,
            },
        ):
            ws = await self.socket(self.user)
            await self.send(ws, data)
            self.assertEqual((await ws.receive_output())["type"], "websocket.close")
            await self.end(ws)
        self.upstream.assert_not_called()
        self.assertFalse(await Order.objects.aexists())

    async def test_grant_and_tab_isolation_heartbeat_logout(self):
        first = await self.socket(self.user)
        second = await self.socket(self.user)
        other = await self.socket(self.other)
        await self.watch(first, symbols=[self.contract])
        await self.read(first, "heartbeat")
        await self.watch(second)
        await self.read(second, "heartbeat")
        await self.watch(other, scope=self.other_scope)
        await self.read(other, "heartbeat")
        self.assertEqual(len(stream._groups), 2)
        self.assertEqual(len(stream._groups[self.key].clients), 2)
        tick = {"price": 100.25, "stamp": self.ts}
        emit = feed._LISTENERS[self.key]
        await asyncio.to_thread(emit, self.contract, tick)
        self.assertEqual(await self.read(first, "ticks"), {self.contract: tick})
        emit(fyers.INDEXES[0], dict(tick, stamp=self.ts - 11))
        self.assertTrue(await second.receive_nothing(timeout=0.07))
        emit(fyers.INDEXES[1], tick)
        for ws in (first, second):
            self.assertEqual(await self.read(ws, "ticks"), {fyers.INDEXES[1]: tick})
        self.assertTrue(await other.receive_nothing(timeout=0.07))
        await database_sync_to_async(self.post)(self.user, "logout", {})
        for ws in (first, second):
            self.assertEqual((await ws.receive_output())["code"], 4401)
        feed._LISTENERS[self.other_key](fyers.INDEXES[0], tick)
        self.assertIn(fyers.INDEXES[0], await self.read(other, "ticks"))
        await self.end(first, second, other)
        self.assertFalse(stream._groups)
        self.assertFalse(feed._LISTENERS)

    async def test_push_reports_refresh_pause_and_expiry(self):
        ws = await self.socket(self.user)
        await self.watch(ws, research=True)
        result = await self.read(ws, "report")
        self.assertEqual(len(result["indices"]), 2)
        self.assertFalse(result["calls"])
        await self.send(ws, {"type": "refresh"})
        self.assertEqual((await self.read(ws, "report"))["asOf"], self.ts)
        await self.watch(ws, research=False)
        await self.read(ws, "heartbeat")
        self.assertFalse(await Order.objects.aexists())
        await Grant.objects.filter(pk=self.key).adelete()
        stream._groups[self.key].configure.set()
        self.assertEqual((await ws.receive_output(timeout=3))["code"], 4401)
        await self.end(ws)
