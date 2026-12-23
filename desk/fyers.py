"""Narrow FYERS client. Authentication and market payloads stay request-local."""

import csv
import hashlib
import io
import math
import re
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from .security import Refused

IST = ZoneInfo("Asia/Kolkata")
HOST = "https://api-t1.fyers.in"
INDEXES = ("NSE:NIFTY50-INDEX", "NSE:NIFTYBANK-INDEX")
SEGMENTS = ("NSE_CM", "BSE_CM", "NSE_FO")
_lock = threading.Lock()
_directory = {}


def now():
    return datetime.now(IST)


def number(x):
    n = float(x)
    if not math.isfinite(n) or abs(n) > 1e16:
        raise Refused("Invalid price or quantity.", 502)
    return n


def call(path, auth=None, params=None, body=None, method=None):
    headers = {"version": "3", "Accept": "application/json"}
    if auth:
        headers["Authorization"] = auth["id"] + ":" + auth["token"]
    r = requests.request(
        method or ("POST" if body is not None else "GET"),
        HOST + path,
        headers=headers,
        params=params,
        json=body,
        timeout=(4, 9),
        allow_redirects=False,
    )
    if r.status_code == 429:
        raise Refused("Broker rate limit reached. Pause before retrying.", 429)
    if r.status_code in (401, 403):
        raise Refused(
            "FYERS session or permission unavailable. Reconnect to continue.", 401
        )
    data = r.json()
    if r.status_code not in (200, 201) or data.get("s") != "ok":
        raise Refused(
            "FYERS could not complete this request. Check permissions and session.", 502
        )
    return data


def exchange(app, code):
    key = hashlib.sha256((app["id"] + ":" + app["secret"]).encode()).hexdigest()
    token = call(
        "/api/v3/validate-authcode",
        body={"grant_type": "authorization_code", "appIdHash": key, "code": code},
    )["access_token"]
    if not isinstance(token, str) or not 12 <= len(token) <= 8192:
        raise Refused("Invalid broker response.")
    auth = {"id": app["id"], "token": token}
    profile = call("/api/v3/profile", auth)["data"]
    uid = profile["fy_id"]
    if not re.fullmatch("[A-Za-z0-9_-]{3,40}", uid):
        raise Refused("Profile could not be verified.")
    return auth, uid


def parse(raw, segment, day):
    exchange = segment[:3]
    for r in csv.reader(io.StringIO(raw.decode("utf-8-sig"))):
        if (
            len(r) < 17
            or not r[9].startswith(exchange + ":")
            or not re.fullmatch(r"[A-Z0-9&.:%_+\-]{4,80}", r[9])
        ):
            continue
        expiry = ""
        if segment == "NSE_FO":
            expiry = datetime.fromtimestamp(int(r[8]), IST).date().isoformat()
            if expiry < day:
                continue
            kind = "FUT" if r[16] == "XX" else r[16]
            if kind not in ("FUT", "CE", "PE"):
                continue
        else:
            kind = "INDEX" if r[9].endswith("-INDEX") else "CASH"
        yield {
            "symbol": r[9],
            "name": r[1][:95],
            "ticker": r[13],
            "venue": exchange,
            "kind": kind,
            "expiry": expiry,
            "tick": number(r[4] or 0),
            "lot": int(r[3] or 0),
            "code": r[12],
        }


def directory(segment):
    if segment not in SEGMENTS:
        raise Refused("Unsupported market.")
    today = now().date().isoformat()
    with _lock:
        if _directory.get(segment, (None,))[0] != today:
            response = requests.get(
                "https://public.fyers.in/sym_details/" + segment + ".csv",
                timeout=(4, 18),
                allow_redirects=False,
            )
            response.raise_for_status()
            rows = {
                item["symbol"]: item for item in parse(response.content, segment, today)
            }
            if not rows:
                raise Refused("Instrument directory unavailable.", 503)
            _directory[segment] = (today, rows)
        return _directory[segment][1]


def lookup(symbol):
    if not isinstance(symbol, str) or len(symbol) > 80:
        raise Refused("Invalid symbol.")
    segment = "BSE_CM" if symbol.startswith("BSE:") else "NSE_CM"
    found = directory(segment).get(symbol)
    if not found and symbol.startswith("NSE:"):
        found = directory("NSE_FO").get(symbol)
    if not found:
        raise Refused("Choose an active instrument from the search results.")
    return found


def search(segment, query):
    q = query.strip().upper()
    if len(q) > 60:
        raise Refused("Search text is too long.")
    records = directory(segment).values()
    matches = [x for x in records if q in x["symbol"] or q in x["name"].upper()]
    matches.sort(
        key=lambda x: (
            x["ticker"] != q,
            not x["symbol"][4:].startswith(q),
            x["expiry"],
            x["symbol"],
        )
    )
    return matches[:40]


def quotes(auth, symbols):
    if not 1 <= len(symbols) <= 24:
        raise Refused("Choose up to 24 instruments.")
    for s in symbols:
        lookup(s)
    raw = call("/data/quotes", auth, params={"symbols": ",".join(symbols)})
    values = {}
    for q in raw["d"]:
        if q.get("s") != "ok" or q["n"] not in symbols:
            continue
        v = q["v"]
        values[q["n"]] = {
            key: number(v[field]) if v.get(field) != None else None
            for key, field in (
                ("price", "lp"),
                ("change", "ch"),
                ("pct", "chp"),
                ("open", "open_price"),
                ("high", "high_price"),
                ("low", "low_price"),
                ("volume", "volume"),
            )
        }
    if not values:
        raise Refused("No quotes available for this selection.", 502)
    return {"quotes": values, "received": now().isoformat()}


def candles(auth, item, frame):
    if frame not in ("1", "5", "15", "60", "D"):
        raise Refused("Unsupported interval.")
    today = now().date()
    params = {
        "symbol": item["symbol"],
        "resolution": frame,
        "date_format": "1",
        "range_from": str(today - timedelta(days=280 if frame == "D" else 6)),
        "range_to": str(today),
        "cont_flag": "1",
    }
    data = call("/data/history", auth, params=params)
    return [[int(r[0]), *map(number, r[1:6])] for r in data["candles"][-600:]]


def depth(auth, item):
    s = item["symbol"]
    d = call("/data/depth", auth, params={"symbol": s, "ohlcv_flag": 1})["d"][s]

    def levels(side):
        return [
            [number(x["price"]), int(x["volume"])]
            for x in d.get(side, [])[:5]
            if number(x["price"]) > 0 and int(x["volume"]) > 0
        ]

    return {
        "price": number(d["ltp"]),
        "stamp": int(d["ltt"] or 0),
        "bid": levels("bids"),
        "ask": levels("ask"),
        "oi": int(d.get("oi") or 0),
    }


def options(auth, symbol, expiry):
    if symbol not in INDEXES or not re.fullmatch("[0-9]{0,11}", expiry):
        raise Refused("Choose a Nifty index and expiry.")
    data = call(
        "/data/options-chain-v3",
        auth,
        params={"symbol": symbol, "timestamp": expiry, "strikecount": 10},
    )["data"]
    rows = []
    for x in data["optionsChain"]:
        if x.get("option_type") in ("CE", "PE"):
            rows.append(
                {
                    "symbol": x["symbol"],
                    "side": x["option_type"],
                    "strike": number(x["strike_price"]),
                    "price": number(x["ltp"]),
                    "oi": int(x["oi"]),
                }
            )
    return {
        "expiries": [[str(x["expiry"]), x["date"]] for x in data["expiryData"]],
        "rows": rows,
    }


def portfolio(auth, view):
    keys = {"orders": "orderBook", "holdings": "holdings", "positions": "netPositions"}
    if view not in keys:
        raise Refused("Invalid view.")
    data = call("/api/v3/" + view, auth)[keys[view]]
    if not isinstance(data, list):
        raise Refused("Portfolio unavailable.", 502)
    rows = []
    for x in data:
        s = x.get("symbol") or "—"
        if view == "orders":
            status = {
                1: "Cancelled",
                2: "Filled",
                4: "In transit",
                5: "Rejected",
                6: "Pending",
                7: "Expired",
            }.get(x["status"], "Check broker")
            rows.append(
                [
                    s,
                    str(x["id"]),
                    "Buy" if x["side"] == 1 else "Sell",
                    int(x["qty"]),
                    number(x.get("limitPrice") or 0),
                    status,
                ]
            )
        else:
            qty = (
                x.get("remainingQuantity", x.get("quantity"))
                if view == "holdings"
                else x["netQty"]
            )
            rows.append(
                [
                    s,
                    int(qty),
                    number(x["costPrice" if view == "holdings" else "netAvg"]),
                    number(x["ltp"]),
                    number(x["pl"]),
                ]
            )
    return rows
