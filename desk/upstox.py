"""Read-only Upstox adapter. Only the OAuth exchange uses POST."""

import gzip
import json
import os
import re
import threading
from datetime import datetime, timedelta
from urllib.parse import quote

from django.conf import settings

from . import broker_reads, fyers
from .security import Refused, audit, digest

HOST = "https://api.upstox.com"
LOGIN = HOST + "/v2/login/authorization/dialog"
INDEX = dict(
    zip(
        fyers.BENCHMARKS,
        ("NSE_INDEX|Nifty 50", "NSE_INDEX|Nifty Bank", "BSE_INDEX|SENSEX"),
    )
)
_lock = threading.Lock()
_catalog = {}


def config():
    cid, secret, owner = (
        os.getenv("UPSTOX_" + k, "").strip().strip('"\'').strip()
        for k in ("CLIENT_ID", "CLIENT_SECRET", "OWNER_ID")
    )
    if not (cid and secret and owner):
        return None, ""
    return {"id": cid, "secret": secret, "owner": owner}, "u:" + digest(
        "upstox", json.dumps([cid, secret, owner])
    )[:60]


def analytics_config():
    token, owner = (
        os.getenv("UPSTOX_" + k, "").strip().strip('"\'').strip()
        for k in ("ANALYTICS_TOKEN", "OWNER_ID")
    )
    if not token:
        return None, ""
    uid = owner or "analytics"
    return {
        "token": token,
        "owner": uid,
        "has_owner": bool(owner),
    }, "u:a:" + digest("upstox-analytics", json.dumps([token, uid]))[:60]


def _error_code(response):
    try:
        errors = response.json().get("errors") or []
        raw = (
            (errors[0].get("errorCode") or errors[0].get("error_code") or "")
            if errors and isinstance(errors[0], dict)
            else ""
        )
        if isinstance(raw, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", raw):
            return raw
    except (ValueError, TypeError, AttributeError):
        pass
    return "unknown"


def exchange(app, code):
    import requests

    r = requests.post(
        HOST + "/v2/login/authorization/token",
        headers={"Accept": "application/json"},
        data={
            "code": code,
            "client_id": app["id"],
            "client_secret": app["secret"],
            "grant_type": "authorization_code",
            "redirect_uri": settings.ORIGIN + "/oauth/callback",
        },
        timeout=(4, 9),
        allow_redirects=False,
    )
    if r.status_code != 200:
        audit.warning(
            "upstox_token_denied status=%s code=%s", r.status_code, _error_code(r)
        )
        raise Refused("Upstox authorization failed.", 401)
    data = r.json()
    if not data.get("access_token"):
        audit.warning("upstox_token_missing")
        raise Refused("Upstox authorization failed.", 401)
    if data.get("user_id") != app["owner"]:
        audit.warning("upstox_owner_mismatch")
        raise Refused("Upstox account mismatch.", 403)
    return {"provider": "Upstox", "token": data["access_token"]}, data["user_id"]


def get(auth, path, params=None, cache_path=None):
    def fetch():
        import requests

        r = requests.get(
            HOST + path,
            params=params,
            headers={
                "Authorization": "Bearer " + auth["token"],
                "Accept": "application/json",
            },
            timeout=(4, 9),
            allow_redirects=False,
        )
        broker_reads.check_response(r, "upstox")
        if r.status_code in (401, 403):
            audit.warning(
                "upstox_http_denied status=%s code=%s", r.status_code, _error_code(r)
            )
            raise Refused("Check Upstox access and reconnect.", 401)
        if r.status_code != 200:
            audit.warning(
                "upstox_http_error status=%s code=%s", r.status_code, _error_code(r)
            )
            raise Refused("Upstox data unavailable.", 502)
        body = r.json()
        if body.get("status") != "success":
            raise Refused("Upstox request failed.", 502)
        return body["data"], fyers.now().isoformat()

    return broker_reads.read(
        auth,
        cache_path or path,
        {
            "path": path,
            **({"resolution": "1"} if path.endswith("/minutes/1") else {}),
            **(params or {}),
        },
        fetch,
        fyers.now(),
    )


def directory(segment):
    if segment not in fyers.SEGMENTS:
        raise Refused("Unsupported segment.")
    day = fyers.now().date()
    with _lock:
        if _catalog.get(segment, (None,))[0] == day:
            return _catalog[segment][1]
        venue = segment[:3]

        def fetch():
            import requests

            name = venue
            r = requests.get(
                f"https://assets.upstox.com/market-quote/instruments/exchange/{name}.json.gz",
                timeout=(4, 25),
                allow_redirects=False,
            )
            broker_reads.check_response(r, "directory")
            r.raise_for_status()
            return json.loads(gzip.decompress(r.content))

        rows = broker_reads.read(None, "upstox/" + segment, None, fetch, fyers.now())
        cash, derivatives = {}, {}
        reverse = {v: k for k, v in INDEX.items()}
        for row in rows:
            kind = row["instrument_type"]
            key = row["instrument_key"]
            ticker = row.get("trading_symbol", "").upper()
            output = cash
            if row["segment"] == "NSE_FO":
                output = derivatives
                if kind not in ("FUT", "CE", "PE"):
                    continue
                symbol = "NSE:" + ticker.replace(" ", "")
            elif row["segment"] == venue + "_INDEX":
                symbol = reverse.get(
                    key, venue + ":" + ticker.replace(" ", "") + "-INDEX"
                )
                kind = "INDEX"
            elif row["segment"] == venue + "_EQ" and kind in (
                "EQ",
                "A",
                "B",
                "ETF",
                "BE",
                "T",
                "X",
                "XT",
                "M",
            ):
                symbol = venue + ":" + ticker + "-" + kind
                kind = "STOCK"
            else:
                continue
            output[symbol] = {
                "symbol": symbol,
                "name": row.get("name") or ticker,
                "ticker": ticker,
                "venue": venue,
                "kind": kind,
                "asset": "ETF" if "ETF" in (row.get("name") or "").upper() else kind,
                "lot": row.get("lot_size") or 1,
                "tick": (row.get("tick_size") or 5) / 100,
                "expiry": row.get("expiry", 0),
                "key": key,
            }
        if not cash:
            raise Refused("Upstox directory unavailable.", 503)
        _catalog[venue + "_CM"] = day, cash
        if venue == "NSE":
            _catalog["NSE_FO"] = day, derivatives
        return _catalog[segment][1]


def lookup(symbol):
    if not isinstance(symbol, str) or not symbol.startswith(("NSE:", "BSE:")):
        raise Refused("Invalid instrument.")
    item = directory(symbol[:3] + "_CM").get(symbol)
    if not item and symbol.startswith("NSE:"):
        item = directory("NSE_FO").get(symbol)
    if not item:
        raise Refused("Unknown Upstox instrument.")
    return item


def key(symbol):
    return INDEX.get(symbol) or lookup(symbol)["key"]


def stocks(scope):
    if scope not in fyers.SCOPES:
        raise Refused("Unknown market.")
    rows = []
    for venue in ("NSE", "BSE"):
        if scope in ("nse", "bse") and scope.upper() != venue:
            continue
        for item in directory(venue + "_CM").values():
            if scope == "indices" and item["kind"] != "INDEX":
                continue
            if scope == "etfs" and item["asset"] != "ETF":
                continue
            rows.append(fyers.compact(item))
    rank = {s: i for i, s in enumerate(fyers.FEATURED)}
    return sorted(rows, key=lambda x: (rank.get(x["symbol"], 99), x["symbol"]))


def search(segment, query):
    if len(query) > 60:
        raise Refused("Search text is too long.")
    terms = query.upper().split()
    return [
        x
        for x in directory(segment).values()
        if all(
            t in (x["symbol"] + " " + x["ticker"] + " " + x["name"]).upper()
            for t in terms
        )
    ][:40]


def snapshots(auth, symbols):
    if not 1 <= len(symbols) <= 50:
        raise Refused("Choose up to 50 instruments.")
    keys = {key(s): s for s in symbols}
    data, stamp = get(
        auth,
        "/v2/market-quote/quotes",
        {"instrument_key": ",".join(sorted(keys))},
        "/data/quotes",
    )
    return {
        keys[x["instrument_token"]]: x
        for x in (data or {}).values()
        if isinstance(x, dict) and x.get("instrument_token") in keys
    }, stamp


def quotes(auth, symbols):
    data, stamp = snapshots(auth, symbols)
    values = {}
    for s, x in data.items():
        if x.get("last_price") is None:
            continue
        o = x.get("ohlc") or {}
        price = fyers.number(x["last_price"])
        base = o.get("close")
        values[s] = {
            "price": price,
            "open": o.get("open"),
            "high": o.get("high"),
            "low": o.get("low"),
            "volume": x.get("volume"),
            "change": price - base if base else None,
            "pct": (price / base - 1) * 100 if base else None,
        }
    return {"quotes": values, "received": stamp}


def depth(auth, item):
    data, stamp = snapshots(auth, [item["symbol"]])
    x = data.get(item["symbol"])
    if not x or x.get("last_price") is None:
        raise Refused("Upstox depth unavailable.", 502)
    book = x.get("depth") or {}

    def levels(side):
        return [
            [p["price"], p["quantity"]]
            for p in (book.get(side) or [])[:5]
            if p.get("price", 0) > 0
        ]

    return {
        "bid": levels("buy"),
        "ask": levels("sell"),
        "price": x["last_price"],
        "oi": x.get("oi"),
        "stamp": int(datetime.fromisoformat(stamp).timestamp()),
    }


def history(auth, symbol, frame, days):
    if frame not in ("1", "5", "15", "60", "D"):
        raise Refused("Unsupported interval.")
    unit = {"D": "days/1", "60": "hours/1"}.get(frame, "minutes/" + frame)
    now = fyers.now()
    today = now.date()
    route = quote(key(symbol), safe="") + "/" + unit

    def read(path):
        data, _ = get(
            auth,
            "/v3/historical-candle/" + path,
            None,
            "/data/history" if path.startswith("intraday/") else "up-history",
        )
        return (data or {}).get("candles") or []

    rows = read(f"{route}/{today - timedelta(days=1)}/{today - timedelta(days=days)}")
    if today.weekday() < 5 and (now.hour, now.minute) >= (9, 15):
        rows = rows + read("intraday/" + route)
    result = {
        int(datetime.fromisoformat(x[0]).timestamp()): [fyers.number(v) for v in x[1:6]]
        for x in rows
    }
    return [[t, *result[t]] for t in sorted(result)]


def candles(auth, item, frame):
    return history(auth, item["symbol"], frame, 280 if frame == "D" else 6)[-600:]


def options(auth, symbol, expiry):
    if symbol not in fyers.INDEXES:
        raise Refused("Choose a Nifty index.")
    params = {"instrument_key": key(symbol)}
    contracts, _ = get(auth, "/v2/option/contract", params, "up-contracts")
    dates = sorted({x["expiry"] for x in contracts})
    choices = {
        str(
            int(
                datetime.fromisoformat(d)
                .replace(hour=15, minute=30, tzinfo=fyers.IST)
                .timestamp()
            )
        ): d
        for d in dates
    }
    if not choices or (expiry and expiry not in choices):
        raise Refused("No matching expiry.")
    params["expiry_date"] = choices[expiry] if expiry else dates[0]
    chain, _ = get(auth, "/v2/option/chain", params, "/data/options-chain-v3")
    names = {
        x["instrument_key"]: "NSE:" + x["trading_symbol"].upper().replace(" ", "")
        for x in contracts
    }
    rows = []
    for x in sorted(
        chain, key=lambda x: abs(x["strike_price"] - x["underlying_spot_price"])
    )[:21]:
        for side, field in (("CE", "call_options"), ("PE", "put_options")):
            leg = x.get(field)
            if not leg or not leg.get("market_data"):
                continue
            m = leg["market_data"]
            rows.append(
                {
                    "symbol": names[leg["instrument_key"]],
                    "side": side,
                    "strike": x["strike_price"],
                    "price": m["ltp"],
                    "oi": m.get("oi") or 0,
                }
            )
    return {"rows": rows, "expiries": list(choices.items())}


def portfolio(auth, view):
    if auth.get("mode") == "analytics":
        raise Refused("Upstox Analytics Token is configured for market data only.", 403)
    route = {
        "positions": "portfolio/short-term-positions",
        "holdings": "portfolio/long-term-holdings",
        "orders": "order/retrieve-all",
    }[view]
    data, _ = get(auth, "/v2/" + route, None, "/api/v3/" + view)
    rows = []
    for x in data:
        s = x.get("trading_symbol") or x.get("tradingsymbol")
        if view == "orders":
            rows.append(
                [
                    s,
                    x["order_id"],
                    x["transaction_type"],
                    x["quantity"],
                    x["price"],
                    x["status"],
                ]
            )
        else:
            rows.append(
                [s, x["quantity"], x["average_price"], x["last_price"], x["pnl"]]
            )
    return rows


def trades(auth):
    if auth.get("mode") == "analytics":
        raise Refused("Upstox Analytics Token is configured for market data only.", 403)
    data, _ = get(
        auth, "/v2/order/trades/get-trades-for-day", None, "/api/v3/tradebook"
    )
    return [
        {
            "symbol": x["exchange"].split("_")[0]
            + ":"
            + (x.get("trading_symbol") or x["tradingsymbol"]).replace(" ", "").upper(),
            "orderDateTime": x.get("exchange_timestamp") or x["order_timestamp"],
            "tradePrice": x["average_price"],
            "tradedQty": x["quantity"],
            "side": {"BUY": 1, "SELL": -1}[x["transaction_type"]],
            "exchange": x["exchange"],
            "orderNumber": x["order_id"],
            "tradeNumber": x["trade_id"],
            "productType": x.get("product"),
        }
        for x in data
    ]
