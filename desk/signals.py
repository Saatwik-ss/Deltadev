"""Forward-only, five-minute index forecasts. Broker I/O is market data and fills only."""

import math
import re
from collections import defaultdict, deque
from datetime import datetime, timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Q, Sum

from . import broker_reads, feed, fyers, upstox
from .models import ExecutionDay, Grant, IndexCall, Order
from .security import Refused, sealed, unseal

HORIZON = 300
MAX_AGE = 10
GATE = 0.0001
VERSION = "ridge-5m-v1"
MARKET_OPEN, MARKET_CLOSE = 555, 930
MAX_HISTORY = 7


def market_minute(moment):
    return (
        moment.weekday() < 5
        and MARKET_OPEN <= moment.hour * 60 + moment.minute < MARKET_CLOSE
    )


def latest_ticks(grant):
    """Cheap foreground refresh. No history, training, account book or order calls."""
    now = fyers.now()
    stamp = int(now.timestamp())
    # Avoid writing a database counter on every display tick. Allow multiple tabs.
    key = f"dd-marks-{grant.key}-{stamp // 10}"
    cache.add(key, 0, 20)
    if cache.incr(key) > 40:
        raise Refused("Too many quote refreshes. Close extra tabs.", 429)
    trading = market_minute(now)
    return {
        "asOf": stamp,
        "marketOpen": trading,
        "ticks": feed.latest(grant.key, stamp, MAX_AGE) if trading else {},
    }


def minute_bars(auth, symbol, now):
    """The history timestamp is the bar start. Exclude partial, off-session and dirty rows."""
    day = now.date()
    response = (
        {"candles": upstox.history(auth, symbol, "1", MAX_HISTORY)}
        if auth.get("provider") == "Upstox"
        else fyers.call(
            "/data/history",
            auth,
            params={
                "symbol": symbol,
                "resolution": "1",
                "date_format": "1",
                "range_from": str(day - timedelta(days=MAX_HISTORY)),
                "range_to": str(day),
                "cont_flag": "1",
            },
        )
    )
    bars = {}
    for item in response["candles"]:
        ts = int(item[0])
        if ts % 60 or ts + 60 > now.timestamp() - 2:
            continue
        dt = datetime.fromtimestamp(ts, fyers.IST)
        if not market_minute(dt) or dt.date() < day - timedelta(days=MAX_HISTORY):
            continue
        close = fyers.number(item[4])
        if close > 0:
            bars[ts] = close
    return bars


def fit(bars, minute):
    """Fit a ridge model on intraday-only windows without crossing any missing bar."""
    # The ASGI socket also imports this module for the market clock at boot.
    import numpy as np

    times = np.array(sorted(t for t in bars if t < minute)[-1200:])
    if len(times) < 85 or times[-1] != minute - 60:
        return None
    close = np.array([bars[t] for t in times])
    windows = np.lib.stride_tricks.sliding_window_view(close, 21)
    continuous = times[20:] - times[:-20] == 1200
    if not continuous[-1]:
        return None
    returns = np.diff(windows, axis=1) / windows[:, :-1]
    vol = returns.std(axis=1)
    x = np.column_stack(
        (
            returns[:, -1],
            windows[:, -1] / windows[:, -6] - 1,
            windows[:, -1] / windows[:, 0] - 1,
            vol,
            windows[:, -1] / windows.mean(axis=1) - 1,
        )
    )
    # A sample's fifth subsequent close must already exist at decision time.
    valid = continuous[:-5] & (times[25:] - times[20:-5] == HORIZON)
    train = x[:-5][valid]
    if len(train) < 60 or vol[-1] < 1e-9:
        return None
    y = (close[25:] / close[20:-5] - 1)[valid]
    center = train.mean(axis=0)
    scale = np.maximum(train.std(axis=0), 1e-6)
    z = np.clip((train - center) / scale, -5, 5)
    coef = np.linalg.solve(z.T @ z + 20 * np.eye(z.shape[1]), z.T @ (y - y.mean()))
    estimate = float(y.mean() + np.clip((x[-1] - center) / scale, -5, 5) @ coef)
    strength = x[-1, 2] / (vol[-1] * math.sqrt(20))
    regime = (
        "High volatility"
        if vol[-1] > 1.5 * np.median(train[:, 3])
        else "Uptrend"
        if strength > 1
        else "Downtrend"
        if strength < -1
        else "Sideways"
    )
    return {
        "expected": estimate,
        "reference": float(close[-1]),
        "regime": regime,
        "samples": len(train),
    }


def reconcile(owner, symbol, bars, now):
    pending = IndexCall.objects.filter(
        owner=owner,
        symbol=symbol,
        close__isnull=True,
        target__lte=now - 2,
        target__gte=now - 86400 * MAX_HISTORY,
    )
    ready = []
    for row in pending:
        price = bars.get(row.target - 60)
        if price is not None:
            row.close = price
            ready.append(row)
    if ready:
        with transaction.atomic():
            IndexCall.objects.filter(close__isnull=True).bulk_update(
                ready, ["close"], batch_size=150
            )


def decision(grant, symbol, tick, estimate, moment):
    now = int(moment.timestamp())
    minute = now - now % 60
    if not market_minute(moment):
        return "Market closed"
    if moment.hour * 60 + moment.minute < MARKET_OPEN + 21:
        return "Warming up until 09:36 IST"
    if moment.hour * 60 + moment.minute > MARKET_CLOSE - 5:
        return "Session ending"
    if not tick or not 0 <= now - tick["stamp"] <= MAX_AGE or tick["stamp"] < minute:
        return "Waiting for a fresh tick"
    if not estimate:
        return "Waiting for completed bars"
    if now - minute >= 30:
        return "Next decision at the minute"
    price = tick["price"]
    if not math.isfinite(price) or price <= 0:
        return "Price unavailable"
    # Forecast from the last closed bar, rebased to the observed entry tick.
    forecast = estimate["reference"] * (1 + estimate["expected"]) / price - 1
    side = 1 if forecast > GATE else -1 if forecast < -GATE else 0
    IndexCall.objects.get_or_create(
        owner=grant.owner,
        symbol=symbol,
        minute=minute,
        defaults={
            "issued": now,
            "tick": tick["stamp"],
            "target": minute + HORIZON,
            "entry": price,
            "forecast": forecast,
            "side": side,
            "regime": estimate["regime"],
            "model": VERSION,
        },
    )
    return "Recorded"


def describe(row, now):
    actual = row.close / row.entry - 1 if row.close is not None else None
    state = (
        "Open"
        if now < row.target
        else "Awaiting close"
        if now - row.target <= MAX_HISTORY * 86400
        else "Missing close"
    )
    correct = points = None
    if actual is not None:
        state = "Flat"
        if row.side:
            correct = actual * row.side > 0
            points = (row.close - row.entry) * row.side
            state = "Hit" if correct else "Miss"
    return {
        "symbol": row.symbol,
        "model": row.model,
        "minute": row.minute,
        "issued": row.issued,
        "target": row.target,
        "tick": row.tick,
        "entry": row.entry,
        "close": row.close,
        "forecast": row.forecast,
        "direction": {1: "Up", -1: "Down", 0: "Flat"}[row.side],
        "actual": actual,
        "correct": correct,
        "state": state,
        "points": points,
        "regime": row.regime,
    }


def parse_time(value):
    for form in ("%d-%m-%Y %H:%M:%S", "%d-%b-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, form).replace(tzinfo=fyers.IST)
        except ValueError:
            continue
    raise ValueError("Invalid execution timestamp")


def executions(auth, owner, day):
    """Deduplicate exchange fills. Keep personal identifiers and order IDs out of exports."""
    book = (
        upstox.trades(auth)
        if auth.get("provider") == "Upstox"
        else fyers.call("/api/v3/tradebook", auth)["tradeBook"]
    )
    if not isinstance(book, list):
        raise TypeError("Invalid trade book")
    limits = {
        o.broker_id: float(o.body["price"])
        for o in Order.objects.filter(
            owner=owner, sent__date=day, state="submitted"
        ).exclude(broker_id="")
    }
    unique = {}
    skipped = 0
    for item in book:
        try:
            symbol = item["symbol"]
            if not re.fullmatch(r"[A-Z0-9&.:%_+\-]{4,80}", symbol):
                raise ValueError
            dt = parse_time(item["orderDateTime"])
            if dt.date() != day:
                continue
            price = fyers.number(item["tradePrice"])
            qty = int(item["tradedQty"])
            side = int(item["side"])
            exchange = str(item.get("exchange", ""))
            order = str(item["orderNumber"] or "")
            trade = str(item.get("tradeNumber") or item.get("row") or "")
            if not trade or not order or price <= 0 or qty <= 0 or side not in (-1, 1):
                raise ValueError
            limit = limits.get(order)
            key = (exchange, order, trade, symbol)
            unique[key] = {
                "symbol": symbol,
                "time": int(dt.timestamp()),
                "qty": qty,
                "price": price,
                "side": side,
                "product": str(item.get("productType", ""))[:20],
                "slippageBp": side * (price / limit - 1) * 10000 if limit else None,
                "sequence": int(item.get("row") or 0),
            }
        except (TypeError, ValueError, OverflowError, KeyError, Refused):
            skipped += 1
    if book and not unique and skipped:
        raise ValueError("Unreadable trade book")
    return {
        "rows": sorted(unique.values(), key=lambda x: (x["time"], x["sequence"])),
        "skipped": skipped,
    }


def match_fills(fills, calls):
    """Same-day FIFO within symbol and product. Index direction is context only."""
    lots = defaultdict(deque)
    rows = []
    lookup = {(c["symbol"], c["minute"]): c for c in calls}
    for fill in fills:
        s = fill["symbol"]
        key = (s, fill["product"])
        side = fill["side"]
        qty = fill["qty"]
        pnl = closed = 0
        while qty and lots[key] and lots[key][0][0] != side:
            _, amount, entry = lots[key][0]
            count = min(qty, amount)
            pnl += (fill["price"] - entry) * count * (-side)
            closed += count
            qty -= count
            lots[key][0][1] -= count
            if not lots[key][0][1]:
                lots[key].popleft()
        if qty:
            lots[key].append([side, qty, fill["price"]])
        linked = None
        # Upstox may put the expiry after the option type or futures label.
        match = re.fullmatch(
            r"NSE:(BANKNIFTY|NIFTY)(?:\d[A-Z0-9.]*(?:FUT|CE|PE)|(?:\d+(?:\.\d+)?(?:CE|PE)|FUT)\d{1,2}[A-Z]{3}\d{2,4})",
            s,
        )
        if match:
            index = fyers.INDEXES[int(match[1] == "BANKNIFTY")]
            t = fill["time"]
            for offset in range(0, HORIZON, 60):
                candidate = lookup.get((index, t - t % 60 - offset))
                if candidate and candidate["issued"] <= t < candidate["target"]:
                    linked = candidate
                    break
        rows.append(
            {
                **fill,
                "matchedQty": closed,
                "realized": pnl if closed else None,
                "balance": sum(q[0] * q[1] for q in lots[key]),
                "context": linked["direction"] if linked else None,
                "signalTime": linked["issued"] if linked else None,
            }
        )
    return rows


def trade_book(grant, auth, now):
    if auth.get("provider") == "Upstox" and auth.get("mode") == "analytics":
        return {
            "rows": [],
            "skipped": 0,
            "error": "Trade book skipped in Upstox Analytics mode (market data only).",
            "asOf": None,
        }
    day = now.date()
    stamp = int(now.timestamp())
    context = f"trades:{grant.owner}:{day}"
    saved = ExecutionDay.objects.filter(owner=grant.owner, day=day).first()
    error = None
    due = 30 if market_minute(now) else 300
    key = f"dd-book-{grant.key}-{day}-{due}"
    if (not saved or stamp - saved.fetched >= due) and cache.add(
        f"{key}-{stamp // due}", True, due
    ):
        try:
            data = executions(auth, grant.owner, day)
            if not Grant.objects.filter(pk=grant.pk, expires__gt=fyers.now()).exists():
                raise Refused("Reconnect to your broker.", 401)
            saved, _ = ExecutionDay.objects.update_or_create(
                owner=grant.owner,
                day=day,
                defaults={"sealed": sealed(data, context), "fetched": stamp},
            )
            cache.delete(key + "-error")
        except broker_reads.Throttled:
            cache.delete(f"{key}-{stamp // due}")
            cache.set(key + "-error", True, due)
        except (Refused, KeyError, ValueError, TypeError, OSError):
            cache.set(key + "-error", True, due)
    if cache.get(key + "-error"):
        error = "Trade book unavailable. Check broker permissions. Last successful fills retained."
        if {"account", "upstox"} & broker_reads.delays(auth).keys():
            error = "Trade book rate limited. Retaining the last successful fills."
    data = unseal(saved.sealed, context) if saved else {"rows": [], "skipped": 0}
    return {**data, "error": error, "asOf": saved.fetched if saved else None}


def refresh(grant, auth, symbol, moment):
    """Fetch completed history at most once per decision, with bounded gap retries."""
    stamp = int(moment.timestamp())
    minute = stamp - stamp % 60
    trading = market_minute(moment)
    key = f"dd-minutes-{grant.key}-{symbol}-{trading}"
    cached = cache.get(key)
    if (
        cached
        and cached["retry"] > stamp
        and (cached["minute"] == minute or not trading)
    ):
        return cached
    if stamp - minute < 2:
        return {"minute": minute, "estimate": None, "error": None}
    if (
        not trading
        and not IndexCall.objects.filter(
            owner=grant.owner,
            symbol=symbol,
            close__isnull=True,
            target__gte=stamp - MAX_HISTORY * 86400,
            target__lte=stamp - 2,
        ).exists()
    ):
        return {"minute": minute, "estimate": None, "error": None}
    estimate = None
    error = None
    try:
        bars = minute_bars(auth, symbol, moment)
        reconcile(grant.owner, symbol, bars, stamp)
        if trading:
            estimate = fit(bars, minute)
        delay = 60 if minute - 60 in bars else 10
    except broker_reads.Throttled:
        return {
            "minute": minute,
            "estimate": None,
            "error": "Waiting for broker history",
        }
    except (
        Refused,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
        OSError,
    ):
        error = "History unavailable"
        delay = 15
    if not trading:
        delay = 60 if moment.hour == 15 else 300
    current = {
        "minute": minute,
        "estimate": estimate,
        "retry": stamp + delay,
        "error": error,
    }
    cache.set(key, current, delay + 1)
    return current


def monitor(grant, auth):
    started = fyers.now()
    if market_minute(started):
        feed.snapshot(grant, auth)
    else:
        feed.disconnect(grant.key, revoked=False)
    history = {s: refresh(grant, auth, s, started) for s in fyers.INDEXES}
    book = trade_book(grant, auth, started)
    now = fyers.now()
    if not Grant.objects.filter(pk=grant.pk, expires__gt=now).exists():
        feed.disconnect(grant.key)
        raise Refused("Reconnect to your broker.", 401)
    stamp = int(now.timestamp())
    minute = stamp - stamp % 60
    ticks, connection = (
        feed.snapshot(grant, auth)
        if market_minute(now)
        else ({}, "Outside regular hours")
    )
    instruments = []
    for symbol, frame in history.items():
        estimate = frame["estimate"] if frame["minute"] == minute else None
        tick = ticks.get(symbol)
        state = decision(grant, symbol, tick, estimate, now)
        instruments.append(
            {
                "symbol": symbol,
                "tick": tick,
                "status": frame["error"] or state,
                "samples": estimate["samples"] if estimate else None,
            }
        )
    records = IndexCall.objects.filter(
        owner=grant.owner, minute__gte=stamp - 30 * 86400
    ).order_by("-minute", "symbol")
    # SQL totals span 30 days. Only recent decisions and today's fills cross the wire.
    correct = Q(side=1, close__gt=F("entry")) | Q(side=-1, close__lt=F("entry"))
    for instrument in instruments:
        history_for_index = records.filter(symbol=instrument["symbol"])
        totals = history_for_index.aggregate(
            calls=Count("id"),
            scored=Count("id", filter=Q(close__isnull=False) & ~Q(side=0)),
            hits=Count("id", filter=correct),
            pending=Count(
                "id",
                filter=Q(close__isnull=True, target__gte=stamp - MAX_HISTORY * 86400),
            ),
            points=Sum((F("close") - F("entry")) * F("side")),
        )
        totals["accuracy"] = (
            totals["hits"] / totals["scored"] if totals["scored"] else None
        )
        instrument["stats"] = totals
    recent = [describe(row, stamp) for row in records[:120]]
    todays = records.filter(
        minute__gte=int(
            now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        )
    )
    book["rows"] = match_fills(
        book["rows"], [describe(row, stamp) for row in todays] if book["rows"] else []
    )
    return {
        "asOf": stamp,
        "retry": broker_reads.delays(auth),
        "feed": connection,
        "marketOpen": market_minute(now),
        "indices": instruments,
        "calls": recent,
        "trades": book,
    }
