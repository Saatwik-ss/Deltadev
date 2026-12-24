"""Read-only browser stream. Each authenticated grant has one feed and research loop."""

import asyncio
import json
import time
from types import SimpleNamespace

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore

from . import broker_reads, feed, fyers, signals, upstox
from .security import Refused, audit, digest, limit, unseal
from .views import grant_for

HEARTBEAT = 10
MAX_EXTRA = 21
MAX_TABS = 4
_groups = {}


@database_sync_to_async
def authorized(session_key):
    # Reload the server session instead of trusting the handshake's cached session.
    if not session_key:
        return None
    return grant_for(SimpleNamespace(session=SessionStore(session_key=session_key)))


def validate_symbols(symbols, broker=fyers):
    result = set(fyers.INDEXES)
    for symbol in symbols:
        if symbol in result:
            continue
        try:
            result.add(broker.lookup(symbol)["symbol"])
        except (Refused, OSError, KeyError, ValueError):
            # A delisted contract must not interrupt the index subscription.
            continue
    return result


def research_update(grant, auth):
    limit("signals", grant.owner, 48)
    return signals.monitor(grant, auth)


def next_report(data):
    if not data["marketOpen"]:
        return 30
    now = data["asOf"]
    second = now % 60
    if second < 2:
        return 2 - second
    current = {c["symbol"] for c in data["calls"] if c["minute"] == now - second}
    if second < 30 and len(current) < len(fyers.INDEXES):
        return 3
    return min(15, 62 - second)


class GrantStream:
    """All state except the SDK callback runs on the ASGI loop."""

    def __init__(self, grant, session_key):
        self.grant = grant
        self.session_key = session_key
        self.auth = unseal(grant.sealed, grant.key + grant.owner)
        self.auth["owner"] = grant.owner
        self.loop = asyncio.get_running_loop()
        self.clients = set()
        self.configure = asyncio.Event()
        self.refresh = asyncio.Event()
        self.revoked = False
        self.last_report = None
        self.tasks = []
        feed.listen(grant.key, self.from_worker)

    def from_worker(self, symbol, tick):
        # This callback is invoked by a pipe reader, or by the logout handler.
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.publish, symbol, tick)

    def publish(self, symbol, tick):
        if symbol is None:
            self.revoke()
            return
        if self.revoked:
            return
        now = fyers.now()
        if (
            not signals.market_minute(now)
            or not 0 <= int(now.timestamp()) - tick["stamp"] <= signals.MAX_AGE
        ):
            return
        for client in self.clients:
            if symbol in client.symbols:
                client.ticks[symbol] = tick
                client.pending.set()

    def revoke(self):
        self.revoked = True
        for client in self.clients:
            client.pending.set()
        self.configure.set()
        self.refresh.set()

    def join(self, client, start_research):
        self.clients.add(client)
        self.configure.set()
        if start_research:
            if self.last_report:
                client.enqueue("report", self.last_report)
            self.refresh.set()
        if not self.tasks:
            self.tasks = [
                asyncio.create_task(self.maintain()),
                asyncio.create_task(self.reports()),
            ]

    async def leave(self, client):
        self.clients.discard(client)
        if self.clients:
            self.configure.set()
            return
        if _groups.get(self.grant.key) is self:
            del _groups[self.grant.key]
            feed.listen(self.grant.key, None)
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def maintain(self):
        """Renew access and restart a failed upstream independently of history requests."""
        try:
            while self.clients and not self.revoked:
                self.configure.clear()
                grant = await authorized(self.session_key)
                if not grant or grant.key != self.grant.key:
                    self.revoke()
                    return
                now = fyers.now()
                trading = signals.market_minute(now)
                if trading:
                    symbols = tuple(
                        sorted(set().union(*(c.symbols for c in self.clients)))
                    )
                    ticks, state = await asyncio.to_thread(
                        feed.snapshot, grant, self.auth, symbols
                    )
                    for symbol, tick in ticks.items():
                        self.publish(symbol, tick)
                else:
                    state = "Outside regular hours"
                    await asyncio.to_thread(feed.disconnect, grant.key, revoked=False)
                for client in self.clients:
                    client.enqueue(
                        "heartbeat",
                        {
                            "marketOpen": trading,
                            "feed": state,
                            "retry": broker_reads.delays(self.auth),
                        },
                    )
                try:
                    await asyncio.wait_for(self.configure.wait(), HEARTBEAT)
                except TimeoutError:
                    pass
        except Exception:  # noqa: BLE001 - drop the connection if permission checks fail
            audit.warning("socket_refresh_failed")
            self.revoke()

    async def reports(self):
        # Never block delivery of ticks on broker REST or on database queries.
        run = database_sync_to_async(research_update, thread_sensitive=False)
        while self.clients and not self.revoked:
            if not any(c.research for c in self.clients):
                self.last_report = None
                self.refresh.clear()
                await self.refresh.wait()
                continue
            self.refresh.clear()
            try:
                data = await run(self.grant, self.auth)
                if self.revoked:
                    return
                for client in self.clients:
                    if client.research:
                        client.enqueue("report", data)
                self.last_report = data
                delay = next_report(data)
                if data.get("retry"):
                    delay = min(delay, *data["retry"].values())
            except Exception as exc:  # noqa: BLE001 - keep third-party errors off the wire
                if isinstance(exc, Refused) and exc.status == 401:
                    self.revoke()
                    return
                audit.warning("socket_research_failed %s", type(exc).__name__)
                for client in self.clients:
                    if client.research:
                        client.enqueue(
                            "warning",
                            {
                                "message": "Research update unavailable. Retrying shortly."
                            },
                        )
                delay = 15
            try:
                await asyncio.wait_for(self.refresh.wait(), delay)
            except TimeoutError:
                pass


class TerminalSocket(AsyncWebsocketConsumer):
    """No broker commands. Clients may only set the watch list or request a report."""

    group = None
    writer = None
    research = False

    async def connect(self):
        headers = self.scope["headers"]

        def exact(name, value):
            return [v for k, v in headers if k == name] == [value.encode("ascii")]

        if (
            not exact(b"host", settings.DOMAIN)
            or not exact(b"origin", settings.ORIGIN)
            or self.scope.get("query_string")
        ):
            await self.close()
            return
        self.session_key = self.scope["session"].session_key
        self.grant = await authorized(self.session_key)
        if not self.grant:
            await self.close()
            return
        self.symbols = set()
        self.pending = asyncio.Event()
        self.messages = {}
        self.ticks = {}
        self.started = time.monotonic()
        self.commands = 0
        await self.accept()
        self.writer = asyncio.create_task(self.write_updates())

    def enqueue(self, kind, data):
        # At most one waiting frame per type and one price per watched symbol.
        self.messages[kind] = data
        self.pending.set()

    async def write_updates(self):
        try:
            while True:
                await asyncio.wait_for(self.pending.wait(), HEARTBEAT * 3)
                self.pending.clear()
                if self.group.revoked or time.time() >= self.grant.expires.timestamp():
                    await self.close(4401)
                    return
                messages, self.messages = self.messages, {}
                if self.ticks:
                    messages["ticks"] = self.ticks
                    self.ticks = {}
                for kind, data in messages.items():
                    if self.group.revoked:
                        break
                    frame = {
                        "type": kind,
                        "asOf": int(fyers.now().timestamp()),
                        "data": data,
                    }
                    await asyncio.wait_for(
                        self.send(
                            text_data=json.dumps(
                                frame, allow_nan=False, separators=(",", ":")
                            )
                        ),
                        5,
                    )
        except TimeoutError:
            await self.close(4410)
        except (OSError, RuntimeError):
            return

    async def receive(self, text_data=None, bytes_data=None):
        if not text_data or len(text_data) > 4096:
            await self.close(4400)
            return
        now = time.monotonic()
        if now - self.started >= 10:
            self.started = now
            self.commands = 0
        self.commands += 1
        if self.commands > 12:
            await self.close(4429)
            return
        try:
            message = json.loads(text_data)
        except (ValueError, RecursionError):
            message = None
        if message == {"type": "refresh"} and self.group and self.research:
            self.group.refresh.set()
            return
        if (
            not isinstance(message, dict)
            or set(message) != {"type", "scope", "symbols", "research"}
            or message["type"] != "watch"
            or type(message["research"]) is not bool
            or not isinstance(message["symbols"], list)
            or len(message["symbols"]) > MAX_EXTRA
            or not all(
                isinstance(s, str) and 0 < len(s) <= 80 for s in message["symbols"]
            )
        ):
            await self.close(4400)
            return
        if message["scope"] != digest("journal", self.grant.key):
            await self.close(4401)
            return
        symbols = await asyncio.to_thread(
            validate_symbols,
            message["symbols"],
            upstox if self.grant.revision.startswith("u:") else fyers,
        )
        key = self.grant.key
        # A client can wait after the upgrade or while a directory loads.
        current = await authorized(self.session_key)
        if not current or current.key != key:
            await self.close(4401)
            return
        group = _groups.get(key)
        if not group:
            group = GrantStream(self.grant, self.session_key)
            _groups[key] = group
        if group.revoked:
            await self.close(4401)
            return
        if self not in group.clients and len(group.clients) >= MAX_TABS:
            await self.close(4429)
            return
        self.symbols = symbols
        self.ticks.clear()
        start_research = message["research"] and not self.research
        self.research = message["research"]
        if not self.research:
            self.messages.pop("report", None)
        self.group = group
        group.join(self, start_research)

    async def disconnect(self, code):
        if self.writer:
            self.writer.cancel()
            await asyncio.gather(self.writer, return_exceptions=True)
        if self.group:
            await self.group.leave(self)
