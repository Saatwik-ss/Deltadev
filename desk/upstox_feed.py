"""Upstox V3 LTPC only. The normal connection limit is two, this app uses one."""

import json
import math
import threading
import time
import uuid
from urllib.parse import urlsplit

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from websockets.sync.client import connect

from . import upstox
from .security import Refused, audit


def message_type():
    # Minimal projection of Upstox MarketDataFeedV3.proto. Unknown fields are skipped.
    schema = descriptor_pb2.FileDescriptorProto(name="ltpc.proto", syntax="proto3")

    def message(name, *fields):
        rec = schema.message_type.add(name=name)
        for i, (field, kind) in enumerate(fields, 1):
            f = rec.field.add(
                name=field,
                number=i,
                type=kind if isinstance(kind, int) else 11,
                label=1,
            )
            if isinstance(kind, str):
                f.type_name = "." + kind
        return rec

    message("Price", ("ltp", 1), ("ltt", 3))
    message("Feed", ("ltpc", "Price"))
    message("Entry", ("key", 9), ("value", "Feed"))
    response = message("Response", ("kind", 5), ("feeds", "Entry"))
    response.field[1].label = 3
    return message_factory.GetMessageClass(
        descriptor_pool.DescriptorPool().Add(schema).message_types_by_name["Response"]
    )


Response = message_type()
_slot = threading.Lock()


def updates(raw, names, now):
    for entry in Response.FromString(raw).feeds:
        symbol = names.get(entry.key)
        price = entry.value.ltpc
        stamp = price.ltt // 1000
        if (
            symbol
            and 0 <= now - stamp <= 10
            and math.isfinite(price.ltp)
            and price.ltp > 0
        ):
            yield symbol, {"price": price.ltp, "stamp": stamp}


def subscribe(ws, method, keys):
    if keys:
        ws.send(
            json.dumps(
                {
                    "guid": uuid.uuid4().hex,
                    "method": method,
                    "data": {"mode": "ltpc", "instrumentKeys": sorted(keys)},
                }
            ).encode()
        )


class Stream:
    def __init__(self, grant, auth, symbols):
        self.key = grant.key
        self.expires = grant.expires.timestamp()
        self.last_use = time.monotonic()
        self.symbols = symbols
        self.ticks = {}
        self.changed = threading.Event()
        self.stopped = threading.Event()
        self.reaper = threading.Thread(target=self.run, args=(auth,), daemon=True)
        self.reaper.start()

    def receive(self, ws, names, failed):
        from . import feed

        try:
            for raw in ws:
                for symbol, tick in updates(raw, names, int(time.time())):
                    with feed._LOCK:
                        if self.stopped.is_set() or time.time() >= self.expires:
                            return
                        if symbol not in self.symbols or tick["stamp"] < self.ticks.get(
                            symbol, {}
                        ).get("stamp", 0):
                            continue
                        self.ticks[symbol] = tick
                        listener = feed._LISTENERS.get(self.key)
                    if listener:
                        listener(symbol, tick)
        except Exception:  # noqa: BLE001 - never log signed URLs or raw broker frames
            if not self.stopped.is_set():
                audit.warning("upstox_stream_interrupted")
        finally:
            failed.set()
            self.changed.set()

    def session(self, auth):
        data, _ = upstox.get(auth, "/v3/feed/market-data-feed/authorize")
        url = data["authorized_redirect_uri"]
        parsed = urlsplit(url)
        if parsed.scheme != "wss" or not (parsed.hostname or "").endswith(
            ".upstox.com"
        ):
            raise Refused("Invalid market stream.")
        if self.stopped.is_set():
            return
        with connect(
            url,
            open_timeout=7,
            close_timeout=2,
            ping_interval=30,
            ping_timeout=15,
            compression=None,
            max_queue=8,
        ) as ws:
            names = {}
            failed = threading.Event()
            reader = threading.Thread(
                target=self.receive, args=(ws, names, failed), daemon=True
            )
            reader.start()
            while self.active() and not failed.is_set():
                self.changed.clear()
                desired = {upstox.key(s): s for s in self.symbols}
                if len(desired) > 86:
                    raise Refused("Too many subscriptions.")
                removed = names.keys() - desired.keys()
                added = desired.keys() - names.keys()
                subscribe(ws, "unsub", removed)
                for k in removed:
                    names.pop(k, None)
                names.update(desired)
                subscribe(ws, "sub", added)
                while (
                    self.active() and not failed.is_set() and not self.changed.wait(10)
                ):
                    pass

    def active(self):
        from .feed import IDLE

        return (
            not self.stopped.is_set()
            and time.monotonic() - self.last_use < IDLE
            and time.time() < self.expires
        )

    def run(self, auth):
        from . import feed

        try:
            delay = 1
            while self.active():
                started = time.monotonic()
                try:
                    with _slot:
                        if self.active():
                            self.session(auth)
                except Exception as exc:  # noqa: BLE001 - don't expose authorization URLs
                    if isinstance(exc, Refused) and exc.status == 401:
                        break
                    delay = max(delay, getattr(exc, "seconds", 0))
                if not self.active():
                    break
                if time.monotonic() - started > 60:
                    delay = 1
                deadline = time.monotonic() + delay
                while self.active() and time.monotonic() < deadline:
                    self.stopped.wait(min(10, deadline - time.monotonic()))
                delay = min(delay * 2, 60)
        finally:
            self.stopped.set()
            with feed._LOCK:
                if feed._FEEDS.get(self.key) is self:
                    del feed._FEEDS[self.key]
                    feed._RETRY[self.key] = time.monotonic() + 30
