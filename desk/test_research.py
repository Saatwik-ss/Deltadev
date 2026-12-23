"""Reproducibility, accounting, input boundaries and read-only research checks."""

import json
import math
from copy import deepcopy
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
from django.conf import settings
from django.test import Client, SimpleTestCase, TestCase

from . import explorer, research, sources, volatility
from .security import Refused


def prices(phase=0, count=130):
    return [
        {
            "date": str(date(2024, 1, 1) + timedelta(days=i)),
            "open": 100 + i * 0.1,
            "close": 100 + i * 0.1 + math.sin(i * 0.6 + phase),
            "volume": 2000 + i,
            "eps": 4.5,
        }
        for i in range(count)
    ]


def example():
    return {
        "symbol": "ABC",
        "benchmark": "BENCH",
        "series": {"ABC": prices(), "BENCH": prices(1)},
    }


class ResearchTests(SimpleTestCase):
    def test_no_future_price_leakage_and_contributions(self):
        data = example()
        base = research.backtest(data)
        data["series"]["ABC"][95]["close"] *= 1.5
        changed = research.backtest(data)
        self.assertEqual(base["log"][:34], changed["log"][:34])
        self.assertEqual(base["log"][34]["forecast"], changed["log"][34]["forecast"])
        self.assertNotEqual(base["log"][34]["actual"], changed["log"][34]["actual"])
        self.assertAlmostEqual(
            base["latest"]["forecast"],
            base["latest"]["intercept"]
            + sum(row["contribution"] for row in base["drivers"]),
        )
        self.assertTrue(all(f["trainedThrough"] < f["start"] for f in base["folds"]))
        self.assertEqual(base["drivers"][4]["observations"], 0)
        json.dumps(base, allow_nan=False)

    def test_walk_forward_matches_prospective_signal(self):
        data = example()
        full = research.backtest(data)
        for n in [81, 92, 109, 120]:
            subset = {k: v[:n] for k, v in data["series"].items()}
            latest = research.backtest({**data, "series": subset})["latest"]
            daily = full["log"][n - 61]
            self.assertAlmostEqual(latest["forecast"], daily["forecast"])
            self.assertEqual(latest["signal"], daily["signal"])

    def test_execution_costs_reconcile(self):
        data = example()
        data.update(strategy="momentum", broker=2, tax=3, slip=4, capital=10000)
        report = research.backtest(data)
        gross = 0
        for bar, trade in zip(data["series"]["ABC"][61:], report["log"]):
            gross += trade["units"] * (bar["close"] - bar["open"])
            self.assertEqual(bar["date"], trade["session"])
        self.assertGreater(report["stats"]["costs"], 0)
        a = report["attribution"]
        self.assertAlmostEqual(
            a["net"],
            sum(r["attributed"] for r in report["drivers"])
            + a["intercept"]
            + a["residual"]
            + a["costs"],
        )
        self.assertAlmostEqual(
            10000 + gross - report["stats"]["costs"], report["log"][-1]["equity"]
        )
        self.assertAlmostEqual(
            report["stats"]["return"], report["log"][-1]["equity"] / 10000 - 1
        )

    def test_empty_trades_and_event_study(self):
        data = example()
        bars = data["series"]["ABC"]
        data["capital"] = 1
        data["events"] = [
            {"date": bars[100]["date"], "event": "Split"},
            {"date": "2030-01-01", "event": "Macro"},
        ]
        report = research.backtest(data)
        self.assertEqual(report["stats"]["trades"], 0)
        self.assertIsNone(report["stats"]["winRate"])
        self.assertIsNone(report["stats"]["sharpe"])
        self.assertAlmostEqual(
            report["events"][0]["day5"], bars[105]["close"] / bars[99]["close"] - 1
        )
        self.assertIsNone(report["events"][1]["session"])
        json.dumps(report, allow_nan=False)

    def test_invalid_panels(self):
        for invalid in (
            [*prices(), prices()[0]],
            prices()[:15],
            [{**row, "open": float("nan")} for row in prices()],
        ):
            with self.assertRaises(ValueError):
                research.aligned({"ABC": invalid})
        with self.assertRaises(ValueError):
            research.backtest({**example(), "broker": -1})

    def test_portfolio_risk_and_rebalancing(self):
        data = example()
        data["series"]["XYZ"] = prices(2)
        for method in ("equal", "variance", "sharpe"):
            result = research.portfolio({**data, "method": method})
            self.assertAlmostEqual(sum(r["weight"] for r in result["allocation"]), 1)
            self.assertAlmostEqual(sum(r["riskShare"] for r in result["allocation"]), 1)
            self.assertAlmostEqual(sum(r["change"] for r in result["allocation"]), 0)
            self.assertTrue(all(r["weight"] >= 0 for r in result["allocation"]))
            self.assertGreaterEqual(result["stats"]["cvar95"], result["stats"]["var95"])
            self.assertTrue(np.allclose(np.diag(result["correlation"]), 1))
            self.assertEqual(len(result["equity"]), len(result["days"]))
        changed = deepcopy(data)
        changed["series"]["ABC"][-1]["close"] *= 2
        self.assertEqual(
            research.portfolio(data)["rebalances"],
            research.portfolio(changed)["rebalances"],
        )

    def test_options_iv_put_call_parity_and_payoff(self):
        spot = 100
        rows = []
        for sign, side in [(1, "CE"), (-1, "PE")]:
            price, greeks = volatility.value(spot, 100, 1, 0.05, 0.2, sign)
            self.assertAlmostEqual(price, 10.45058 if sign == 1 else 5.57353, places=4)
            self.assertAlmostEqual(greeks["gamma"], 0.018762, places=5)
            rows.append(
                {
                    "side": side,
                    "price": price,
                    "strike": 100,
                    "oi": 50 if sign == 1 else 100,
                }
            )
        result = volatility.analyze(
            {
                "spot": spot,
                "rows": rows,
                "rate": 5,
                "days": 365,
                "legs": {"0": 1, "1": 1},
            }
        )
        self.assertAlmostEqual(result["pcr"], 2)
        self.assertEqual(result["pain"], 100)
        self.assertAlmostEqual(result["rows"][0]["iv"], 0.2)
        self.assertAlmostEqual(
            result["rows"][0]["delta"] - result["rows"][1]["delta"], 1
        )
        self.assertAlmostEqual(dict(result["payoff"])[100], -result["premium"])
        self.assertIsNone(volatility.implied(100, 90, 1, 0.05, 1, 1)["iv"])

    def test_declared_commands_only(self):
        with patch.object(explorer, "commands", return_value=sources.routes()):
            for route in (
                "/user/credentials",
                "/extra/model/__class__",
                "/extra/model/top_retail",
            ):
                with self.assertRaises(Refused):
                    explorer.run(
                        "query", {"route": route, "args": {"path": "file:///tmp/a"}}
                    )
            out = explorer.run(
                "query",
                {
                    "route": "/extra/model/top_retail",
                    "args": {"data": [{"symbol": "A", "buys": 20, "sells": 6}]},
                },
            )
            self.assertEqual(out["results"][0]["net"], 14)


class ResearchAPI(TestCase):
    def test_request_boundary(self):
        c = Client(enforce_csrf_checks=True)
        c.get("/")
        url = "/api/lab/backtest"
        params = {
            "content_type": "application/json",
            "HTTP_ORIGIN": settings.ORIGIN,
            "HTTP_HOST": settings.DOMAIN,
        }
        self.assertEqual(c.post(url, "{}", **params).status_code, 403)
        params["HTTP_X_CSRFTOKEN"] = c.session["_csrftoken"]
        response = c.post(url, json.dumps(example()), **params)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(c.get(url).status_code, 405)
        self.assertEqual(c.post("/api/lab/send", "{}", **params).status_code, 404)
        self.assertEqual(
            c.post(
                "/api/lab/catalog", "{}", REMOTE_ADDR="203.0.113.1", **params
            ).status_code,
            403,
        )
        self.assertEqual(
            c.post(url, " " * (2 * 1024 * 1024 + 1), **params).status_code, 413
        )
        self.assertEqual(
            c.post(
                url, "{}", **{**params, "HTTP_ORIGIN": "https://untrusted.invalid"}
            ).status_code,
            403,
        )
        self.assertEqual(c.get("/charts/frame")["X-Frame-Options"], "SAMEORIGIN")
        self.assertNotIn("unsafe-inline", c.get("/")["Content-Security-Policy"])
