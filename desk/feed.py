"""Grant-scoped WebSocket bridge. The FYERS SDK uses a process-wide singleton."""

import atexit
import json
import math
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from django.conf import settings

from .fyers import INDEXES

_LOCK = threading.Lock()
_FEEDS = {}
_RETRY = {}
IDLE = 75


def interpreter():
    directory = Path(settings.BASE_DIR) / ".venv-feed"
    binary = directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return Path(os.environ.get("FYERS_FEED_PYTHON") or binary)


class Stream:
    def __init__(self, grant, auth):
        self.key = grant.key
        self.expires = grant.expires.timestamp()
        self.last_use = self.last_message = time.monotonic()
        self.ticks = {}
        self.stopped = threading.Event()
        self.directory = tempfile.TemporaryDirectory(prefix="dd-feed-")
        # No broker account secrets in the command line or inherited environment.
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LANG",
                "HOME",
                "USERPROFILE",
                "SSL_CERT_FILE",
                "REQUESTS_CA_BUNDLE",
            }
        }
        self.process = subprocess.Popen(
            [
                str(interpreter()),
                "-I",
                "-B",
                "-u",
                str(Path(__file__).resolve().with_name("feed_worker.py")),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=self.directory.name,
            env=env,
            text=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            self.process.stdin.write(
                json.dumps(
                    {
                        "access": auth["id"] + ":" + auth["token"],
                        "symbols": INDEXES,
                    }
                )
                + "\n"
            )
            self.process.stdin.flush()
        except OSError:
            self.close()
            self.directory.cleanup()
            raise
        threading.Thread(target=self.read, daemon=True).start()
        self.reaper = threading.Thread(target=self.reap, daemon=True)
        self.reaper.start()

    def read(self):
        try:
            for line in self.process.stdout:
                symbol, stamp, price = json.loads(line)
                if symbol not in INDEXES or not math.isfinite(price) or price <= 0:
                    continue
                if not time.time() - 30 <= stamp <= time.time() + 2:
                    continue
                with _LOCK:
                    if stamp >= self.ticks.get(symbol, {}).get("stamp", 0):
                        self.ticks[symbol] = {"price": price, "stamp": stamp}
                        self.last_message = time.monotonic()
        except (ValueError, TypeError, OSError):
            pass
        finally:
            self.stopped.set()

    def reap(self):
        while not self.stopped.wait(1):
            now = time.monotonic()
            if (
                now - self.last_use > IDLE
                or now - self.last_message > 45
                or time.time() >= self.expires
            ):
                break
        with _LOCK:
            if _FEEDS.get(self.key) is self:
                del _FEEDS[self.key]
                if time.monotonic() - self.last_use <= IDLE:
                    _RETRY[self.key] = time.monotonic() + 15
        self.close()
        self.directory.cleanup()

    def close(self):
        self.stopped.set()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


def snapshot(grant, auth):
    if not interpreter().is_file():
        return {}, "Install requirements-feed.txt in .venv-feed to receive index ticks."
    with _LOCK:
        now = time.monotonic()
        for key in list(_RETRY):
            if _RETRY[key] <= now:
                del _RETRY[key]
        if grant.key in _RETRY:
            return {}, "Data socket disconnected. Retrying shortly."
        if grant.key not in _FEEDS:
            try:
                _FEEDS[grant.key] = Stream(grant, auth)
            except OSError:
                _RETRY[grant.key] = now + 15
                return {}, "Cannot start the isolated FYERS data feed."
        stream = _FEEDS[grant.key]
        stream.last_use = now
        if stream.stopped.is_set():
            return {}, "Data socket disconnected."
        latest = max((v["stamp"] for v in stream.ticks.values()), default=0)
        state = (
            "Streaming" if latest >= time.time() - 10 else "Waiting for exchange ticks"
        )
        return dict(stream.ticks), state


def disconnect(key):
    with _LOCK:
        stream = _FEEDS.pop(key, None)
        if stream:
            stream.stopped.set()
        _RETRY.pop(key, None)
    if stream:
        # Let the worker close its SDK log before TemporaryDirectory is finalized.
        stream.reaper.join(timeout=3)


@atexit.register
def shutdown():
    with _LOCK:
        sessions = list(_FEEDS)
    for key in sessions:
        disconnect(key)
