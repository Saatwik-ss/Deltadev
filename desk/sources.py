"""Supplementary read-only datasets outside the bundled OpenBB provider coverage."""

import csv
import json
import os
import re
from datetime import date

import requests

from .security import Refused

SCREENS = (
    "day_gainers",
    "day_losers",
    "most_actives",
    "undervalued_large_caps",
    "undervalued_growth_stocks",
    "aggressive_small_caps",
    "growth_technology_stocks",
)
# Endpoint, required fields, optional fields
FMP = {
    "revenue_by_product": ("revenue-product-segmentation", "symbol", "period limit"),
    "revenue_by_geography": (
        "revenue-geographic-segmentation",
        "symbol",
        "period limit",
    ),
    "employees": ("employee-count", "symbol", "limit"),
    "transcript": ("earning-call-transcript", "symbol year quarter", ""),
    "esg_scores": ("esg-disclosures", "symbol", ""),
    "peers": ("stock-peers", "symbol", ""),
    "forward_eps_sales_ebitda": ("analyst-estimates", "symbol period", "limit"),
    "sector_metrics": ("sector-performance-snapshot", "date", "exchange sector"),
    "industry_metrics": ("industry-performance-snapshot", "date", "exchange industry"),
    "senate_trades": ("senate-trades", "symbol", ""),
    "house_trades": ("house-trades", "symbol", ""),
    "world_news": ("news/general-latest", "", "limit"),
    "economic_calendar": ("economic-calendar", "", "from to"),
    "crypto_search": ("cryptocurrency-list", "", ""),
    "fx_snapshot": ("batch-forex-quotes", "", ""),
    "reported_financials": (
        "financial-statement-full-as-reported",
        "symbol",
        "period limit",
    ),
    "key_metrics_ttm": ("key-metrics-ttm", "symbol", ""),
}


def routes():
    out = {}

    def add(source, key, required="", optional="", description=""):
        fields = [
            {
                "name": f,
                "type": "int"
                if f in {"year", "quarter", "limit"}
                else "list"
                if f == "data"
                else "str",
                "optional": f in optional.split(),
            }
            for f in (required + " " + optional).split()
        ]
        out[f"/extra/{source}/{key}"] = {
            "description": description
            or key.replace("_", " ").capitalize() + " · " + source,
            "parameters": {"standard": fields},
        }

    for key in SCREENS:
        add("yahoo", key)
    add(
        "yahoo",
        "historical",
        "symbol",
        "period",
        "Daily OHLCV for up to 12 comma-separated tickers. Include a benchmark, e.g. RELIANCE.NS,^NSEI. Default period is 1y.",
    )
    for key in (
        "major_holders",
        "institutional_holders",
        "share_statistics",
        "corporate_events",
        "forward_pe",
        "trailing_dividend_yield",
        "option_snapshot",
        "unusual_options",
    ):
        add("yahoo", key, "symbol", "expiry" if "option" in key else "")
    for key, (_, required, optional) in FMP.items():
        add(
            "fmp",
            key,
            required,
            optional,
            f"{key.replace('_', ' ').capitalize()} · requires FMP_API_KEY and feed access.",
        )
    add("finra", "short_volume", "date", "symbol")
    add(
        "model",
        "svensson_curve",
        "data",
        description="Fit a Nelson–Siegel–Svensson curve to 6+ rows of tenor (years) and yield.",
    )
    add(
        "model",
        "top_retail",
        "data",
        description="Rank a supplied retail activity panel by net purchases. Fields are symbol, buys, sells.",
    )
    add(
        "model",
        "sp500_multiples",
        "data",
        description="Aggregate an S&P 500 constituent panel. Fields are marketCap, netIncome, revenue, bookValue.",
    )
    add(
        "model",
        "dark_pool_prints",
        "data",
        "symbol",
        "Filter and rank licensed off-exchange prints by notional. Supply symbol, price, size and venue.",
    )
    return out


def model(key, args):
    rows = args["data"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise Refused("Supply a JSON array of data rows.")
    if key == "top_retail":
        return sorted(
            [{**r, "net": float(r["buys"]) - float(r["sells"])} for r in rows],
            key=lambda r: -r["net"],
        )
    if key == "dark_pool_prints":
        return sorted(
            [
                {**r, "notional": float(r["price"]) * float(r["size"])}
                for r in rows
                if not args.get("symbol") or r["symbol"] == args["symbol"]
            ],
            key=lambda r: -r["notional"],
        )
    if key == "sp500_multiples":
        total = sum(float(r["marketCap"]) for r in rows)
        result = {"count": len(rows)}
        for metric, field in (
            ("P/E", "netIncome"),
            ("P/S", "revenue"),
            ("P/B", "bookValue"),
        ):
            denom = sum(float(r[field]) for r in rows)
            result[metric] = total / denom if denom > 0 else None
        return [result]
    import numpy as np
    from scipy.optimize import least_squares

    tenor, yields = np.array([[float(r["tenor"]), float(r["yield"])] for r in rows]).T
    if len(set(tenor)) < 6 or min(tenor) <= 0:
        raise Refused("Supply at least six distinct positive tenors.")

    def curve(p, t):
        b0, b1, b2, b3, tau, tau2 = p
        x, y = t / tau, t / tau2
        a, b = -np.expm1(-x) / x, -np.expm1(-y) / y
        return b0 + b1 * a + b2 * (a - np.exp(-x)) + b3 * (b - np.exp(-y))

    fit = least_squares(
        lambda p: curve(p, tenor) - yields,
        [yields[-1], 0, 0, 0, 1, 5],
        bounds=([-np.inf] * 4 + [0.01, 0.01], [np.inf] * 4 + [100, 100]),
        max_nfev=500,
    )
    if not fit.success:
        raise Refused("Curve fit did not converge.")
    grid = np.linspace(min(tenor), max(tenor), 100)
    return [{"tenor": t, "yield": y} for t, y in zip(grid, curve(fit.x, grid))]


def yahoo(key, args):
    import yfinance as yf

    if key in SCREENS:
        return yf.screen(key, count=50)["quotes"]
    if key == "historical":
        tickers = list(
            dict.fromkeys(s.strip().upper() for s in args["symbol"].split(","))
        )
        if not 1 <= len(tickers) <= 12 or not all(
            re.fullmatch(r"[A-Z0-9.^=-]{1,32}", s) for s in tickers
        ):
            raise Refused("Use up to 12 comma-separated Yahoo tickers.")
        period = args.get("period", "1y")
        if period not in ("6mo", "1y", "2y", "5y", "10y"):
            raise Refused("Use 6mo, 1y, 2y, 5y or 10y.")
        rows = []
        for ticker in tickers:
            frame = yf.Ticker(ticker).history(
                period=period, auto_adjust=True, timeout=12
            )
            if frame.empty:
                raise Refused("No history returned for " + ticker + ".")
            frame = (
                frame[["Open", "High", "Low", "Close", "Volume"]]
                .dropna()
                .rename(columns=str.lower)
            )
            frame.insert(0, "date", frame.index.strftime("%Y-%m-%d"))
            frame.insert(0, "symbol", ticker)
            rows.extend(json.loads(frame.to_json(orient="records")))
        return rows
    symbol = args["symbol"].upper()
    if not re.fullmatch(r"[A-Z0-9.^=-]{1,32}", symbol):
        raise Refused("Use a Yahoo ticker.")
    t = yf.Ticker(symbol)
    if key in {"major_holders", "institutional_holders"}:
        return json.loads(
            getattr(t, key).reset_index().to_json(orient="records", date_format="iso")
        )
    if key == "corporate_events":
        return [json.loads(json.dumps(t.calendar, default=str))]
    if key in {"option_snapshot", "unusual_options"}:
        chain = t.option_chain(args.get("expiry"))
        rows = []
        for side, table in (("call", chain.calls), ("put", chain.puts)):
            for r in json.loads(table.to_json(orient="records", date_format="iso")):
                ratio = (
                    (r.get("volume") or 0) / r["openInterest"]
                    if r.get("openInterest")
                    else None
                )
                if key == "option_snapshot" or (
                    ratio and ratio >= 2 and r["volume"] >= 100
                ):
                    rows.append({"side": side, **r, "volumeToOI": ratio})
        return rows
    info = t.info
    fields = {
        "forward_pe": ["forwardPE", "forwardEps", "currentPrice"],
        "trailing_dividend_yield": [
            "trailingAnnualDividendYield",
            "trailingAnnualDividendRate",
        ],
        "share_statistics": [
            "sharesOutstanding",
            "floatShares",
            "sharesShort",
            "shortRatio",
            "heldPercentInstitutions",
            "heldPercentInsiders",
        ],
    }[key]
    return [{"symbol": symbol, **{k: info.get(k) for k in fields}}]


def query(route, args):
    _, _, source, key = route.split("/")
    try:
        if source == "model":
            rows = model(key, args)
        elif source == "yahoo":
            rows = yahoo(key, args)
        elif source == "finra":
            day = date.fromisoformat(args["date"]).strftime("%Y%m%d")
            res = requests.get(
                f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{day}.txt",
                timeout=15,
                allow_redirects=False,
            )
            res.raise_for_status()
            rows = [
                r
                for r in csv.DictReader(res.text.splitlines(), delimiter="|")
                if r.get("Symbol")
                and (not args.get("symbol") or r["Symbol"] == args["symbol"].upper())
            ]
        else:
            token = os.getenv("FMP_API_KEY")
            if not token:
                raise Refused(
                    "Set FMP_API_KEY in the local process and restart. Some feeds require a paid plan.",
                    422,
                )
            res = requests.get(
                "https://financialmodelingprep.com/stable/" + FMP[key][0],
                params={**args, "apikey": token},
                timeout=15,
                allow_redirects=False,
            )
            res.raise_for_status()
            rows = res.json()
            if not isinstance(rows, list):
                raise Refused(
                    "No dataset returned. Check FMP plan access and symbols.", 422
                )
        return {
            "results": rows,
            "warnings": [] if rows else ["No matching records."],
            "provider": source,
        }
    except Refused:
        raise
    except Exception:  # noqa: BLE001 - never expose request URLs or provider keys
        raise Refused(
            "Dataset unavailable. Check inputs, provider access and connectivity.", 422
        ) from None
