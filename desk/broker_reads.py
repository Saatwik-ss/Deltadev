"""Process-wide FYERS read budgets for the single-worker ASGI deployment."""

import hashlib
import json
import math
import threading
import time
from collections import deque
from concurrent.futures import Future
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from django.core.cache import cache

from .security import Refused

IST = ZoneInfo("Asia/Kolkata")
# Reserve headroom for manual activity. Windows are rolling except the IST day.
LIMITS = {"data": (4, 45, 4800), "account": (8, 160, 90000), "directory": (3, 15, 500)}
LIMITS["upstox"] = (8, 120, 1800)
TTL = {
    "up-contracts": 900,
    "up-history": 1800,
    "/data/quotes": 8,
    "/data/history": 45,
    "/data/depth": 12,
    "/data/options-chain-v3": 15,
    "/api/v3/positions": 4,
    "/api/v3/orders": 4,
    "/api/v3/holdings": 10,
    "/api/v3/tradebook": 8,
}
_lock = threading.RLock()
_budgets = {}
_pending = {}
_clock = time.monotonic


class Throttled(Refused):
    def __init__(self, pool, seconds):
        super().__init__("FYERS request limit reached.", 429)
        self.pool = pool
        self.seconds = max(1, math.ceil(seconds))


def retry_delay(headers):
    delays = [0]
    for key, scale in (("Retry-After", 1), ("X-Retry-After-Ms", 0.001)):
        value = headers.get(key)
        if not isinstance(value, (int, float, str)):
            continue
        try:
            delay = float(value) * scale
        except ValueError:
            try:
                delay = parsedate_to_datetime(value).timestamp() - time.time()
            except (TypeError, ValueError, OverflowError):
                continue
        if math.isfinite(delay):
            delays.append(delay)
    return max(delays)


class Budget:
    def __init__(self):
        self.starts = deque()
        self.day = None
        self.count = 0
        self.strikes = 0
        self.until = 0
        self.probing = False
        self.used = _clock()

    def reserve(self, pool):
        now = self.used = _clock()
        if self.until > now or self.probing:
            raise Throttled(pool, self.until - now)
        second, minute, daily = LIMITS[pool]
        clock = datetime.now(IST)
        if clock.date() != self.day:
            self.day = clock.date()
            self.count = 0
        while self.starts and now - self.starts[0] >= (
            1800 if pool == "upstox" else 60
        ):
            self.starts.popleft()
        if pool == "upstox" and len(self.starts) >= daily:
            self.until = self.starts[0] + 1800
        elif pool != "upstox" and self.count >= daily:
            midnight = clock.replace(
                hour=0, minute=0, second=0, microsecond=0
            ) + timedelta(days=1)
            self.until = now + (midnight - clock).total_seconds()
        elif len(self.starts) >= minute and self.starts[-minute] + 60 > now:
            self.until = self.starts[-minute] + 60
        elif len(self.starts) >= second:
            self.until = self.starts[-second] + 1
        if self.until > now:
            raise Throttled(pool, self.until - now)
        self.probing = self.strikes > 0
        self.count += 1
        self.starts.append(now)
        return now


def owner(auth):
    return auth.get("owner") or hashlib.sha256(auth["token"].encode()).hexdigest()


def delays(auth):
    with _lock:
        now = _clock()
        result = {}
        for pool in LIMITS:
            key = ("public" if pool == "directory" else owner(auth), pool)
            state = _budgets.get(key)
            if state and (state.until > now or state.probing):
                result[pool] = max(1, math.ceil(state.until - now))
        return result


def check_response(response, pool, data=None):
    if getattr(response, "status_code", None) == 429 or (
        isinstance(data, dict) and str(data.get("code")) in ("429", "-429")
    ):
        raise Throttled(pool, retry_delay(getattr(response, "headers", {})))


def read(auth, path, params, fetch, clock):
    """Coalesce identical reads. Return a retry deadline instead of sleeping on a worker."""
    pool = (
        "directory"
        if auth is None
        else "data"
        if path.startswith("/data/")
        else "account"
    )
    if auth and auth.get("provider") == "Upstox":
        pool = "upstox"
    identity = "public" if auth is None else owner(auth)
    fresh = auth and auth.get("fresh")
    ttl = 0 if fresh else TTL.get(path, 0)
    bucket = None
    if ttl and path == "/data/history" and params and params.get("resolution") == "1":
        # A newly closed minute becomes eligible for signals two seconds later.
        ttl = 8
        bucket = int(clock.timestamp() - 2) // 60
    # Cache keys contain neither credentials nor raw query parameters.
    key = (
        "broker:"
        + hashlib.sha256(
            json.dumps([identity, path, params, bucket], sort_keys=True).encode()
        ).hexdigest()
    )
    with _lock:
        if ttl:
            snapshot = cache.get(key)
            if snapshot is not None and _clock() < snapshot[0]:
                return snapshot[1]
        future = None if fresh else _pending.get(key)
        leader = future is None
        if leader:
            budget = _budgets.get((identity, pool))
            if budget is None:
                for k, v in list(_budgets.items()):
                    if _clock() - v.used > 86400 and v.until <= _clock():
                        del _budgets[k]
                budget = _budgets[identity, pool] = Budget()
            start = budget.reserve(pool)
            probe = budget.probing
            future = Future()
            if not fresh:
                _pending[key] = future
    if not leader:
        return future.result(timeout=30)
    try:
        result = fetch()
        with _lock:
            if budget.until <= start:
                budget.strikes = 0
            if ttl:
                cache.set(key, (_clock() + ttl, result), ttl)
            future.set_result(result)
        return result
    except Exception as exc:
        with _lock:
            if isinstance(exc, Throttled):
                # A burst of simultaneous failures counts as one backoff step.
                if budget.until <= start or budget.strikes == 0:
                    budget.strikes = min(6, budget.strikes + 1)
                delay = max(exc.seconds, min(120, 5 * 2 ** (budget.strikes - 1)))
                budget.until = max(budget.until, _clock() + delay)
                exc.seconds = math.ceil(budget.until - _clock())
            future.set_exception(exc)
        raise
    finally:
        with _lock:
            if probe:
                budget.probing = False
            if not fresh:
                _pending.pop(key, None)
