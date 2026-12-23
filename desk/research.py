"""Deterministic daily research, independent of Django, broker state and order APIs."""

import math
from datetime import date

import numpy as np
from scipy.optimize import minimize

VERSION = "1.0"
FACTORS = ("Momentum", "Reversal", "Low volatility", "Volume", "Open interest", "Value")
YEAR = 252


def number(value, low=-1e12, high=1e12):
    if isinstance(value, bool) or not low <= float(value) <= high:
        raise ValueError("Numeric input is outside the permitted range.")
    return float(value)


def ratio(x, y):
    return float(x / y) if abs(y) > 1e-12 else None


def aligned(series, minimum=81):
    if not isinstance(series, dict) or not 1 <= len(series) <= 12:
        raise ValueError("Select up to twelve instruments.")
    books = {}
    for symbol, bars in series.items():
        if (
            not symbol
            or len(symbol) > 80
            or not isinstance(bars, list)
            or len(bars) > 3000
        ):
            raise ValueError("Supply at most 3,000 daily bars per instrument.")
        book = {}
        for b in bars:
            day = date.fromisoformat(b["date"]).isoformat()
            if day in book:
                raise ValueError("Duplicate session in " + symbol)
            book[day] = [number(b["open"], 1e-6), number(b["close"], 1e-6)]
            for key in ("volume", "oi", "eps"):
                x = b.get(key)
                book[day].append(
                    np.nan
                    if x in (None, "")
                    else number(x, -1e12 if key == "eps" else 0)
                )
        books[symbol] = book
    days = sorted(set.intersection(*(set(b) for b in books.values())))
    if len(days) < minimum:
        raise ValueError(f"Need {minimum} common daily sessions. Found {len(days)}.")
    return days, {s: np.array([b[d] for d in days]) for s, b in books.items()}


def risk(returns, rf=0):
    wealth = np.cumprod(np.r_[1.0, 1 + returns])
    drawdown = wealth / np.maximum.accumulate(wealth) - 1
    excess = returns - rf / YEAR
    var = np.quantile(-returns, 0.95)
    return (
        {
            "return": float(wealth[-1] - 1),
            "volatility": float(returns.std(ddof=1) * math.sqrt(YEAR)),
            "sharpe": ratio(excess.mean() * math.sqrt(YEAR), excess.std(ddof=1)),
            "sortino": ratio(
                excess.mean() * math.sqrt(YEAR),
                np.sqrt(np.mean(np.minimum(excess, 0) ** 2)),
            ),
            "omega": ratio(excess[excess > 0].sum(), -excess[excess < 0].sum()),
            "maxDrawdown": float(drawdown.min()),
            "var95": float(var),
            "cvar95": float((-returns[-returns >= var]).mean()),
        },
        wealth,
        drawdown,
    )


def features(bars):
    _, closes, volume, oi, eps = bars.T
    changes = np.diff(closes) / closes[:-1]
    x = np.zeros((len(bars), len(FACTORS)))
    regimes = []
    available = np.zeros_like(x, dtype=bool)
    for t in range(len(bars)):
        if t < 20:
            regimes.append("Warm-up")
            continue
        r = changes[t - 20 : t]
        volatility = max(r.std(), 1e-7)
        momentum = closes[t] / closes[t - 20] - 1
        trend = momentum / (volatility * math.sqrt(20))
        trailing = changes[max(0, t - 60) : t].std()
        regimes.append(
            "High volatility"
            if volatility > 1.4 * trailing
            else "Uptrend"
            if trend > 1
            else "Downtrend"
            if trend < -1
            else "Sideways"
        )
        x[t, :3] = [
            trend,
            (1 - closes[t] / closes[t - 5]) / (volatility * math.sqrt(5)),
            1 - volatility / max(trailing, 1e-7),
        ]
        available[t, :3] = True
        for j, values in enumerate((volume, oi), 3):
            base = values[t - 20 : t].mean()
            if base > 0 and np.isfinite(values[t]):
                x[t, j] = np.sign(r[-1]) * (values[t] / base - 1)
                available[t, j] = True
        if np.isfinite(eps[t]):
            x[t, 5] = eps[t] / closes[t] * 10
            available[t, 5] = True
    return np.clip(x, -4, 4), available, regimes


def event_study(days, close, benchmark, events):
    if not isinstance(events, list) or len(events) > 500:
        raise ValueError("Use up to 500 dated events.")
    results = []
    for event in events:
        d = date.fromisoformat(event["date"]).isoformat()
        i = int(np.searchsorted(days, d))
        row = {"date": d, "event": str(event["event"])[:140], "session": None}
        if days[0] < d <= days[-1]:
            row["session"] = days[i]
            for horizon in (0, 1, 5):
                if i + horizon < len(days):
                    move = close[i + horizon] / close[i - 1] - 1
                    market = benchmark[i + horizon] / benchmark[i - 1] - 1
                    row[f"day{horizon}"] = move
                    row[f"excess{horizon}"] = move - market
        results.append(row)
    return results


def backtest(data):
    symbol, benchmark = data["symbol"], data["benchmark"]
    days, books = aligned({s: data["series"][s] for s in (symbol, benchmark)})
    bars, market = books[symbol], books[benchmark]
    prices = bars[:, 1]
    strategy = data.get("strategy", "ridge")
    if strategy not in ("ridge", "blend", "momentum", "reversal", "crossover"):
        raise ValueError("Unknown strategy.")
    weights = np.array(
        [number(data.get("weights", {}).get(f, 1), -10, 10) for f in FACTORS]
    )
    if strategy in ("blend", "ridge") and not np.any(weights):
        raise ValueError("Choose at least one factor.")
    broker, taxes, slip = (
        number(data.get(k, v), 0, 500) / 10000
        for k, v in (("broker", 1), ("tax", 1), ("slip", 2))
    )
    threshold = number(data.get("threshold", 0), 0, 500) / 10000
    capital = number(data.get("capital", 100000), 1, 1e10)
    x, available, regimes = features(bars)
    # Label t is known only after session t+1 closes. Never fit on label t at t.
    y = prices[1:] / bars[1:, 0] - 1
    first = 60
    folds, log, returns = [], [], []
    attributed = np.zeros(len(FACTORS))
    baseline = residual = 0.0
    cash = capital
    for t in range(first, len(days)):
        if (t - first) % 20 == 0:
            train, labels = x[20:t], y[20:t]
            center = train.mean(axis=0)
            scale = np.maximum(train.std(axis=0), 0.01)
            z = (train - center) / scale * weights
            beta = np.linalg.solve(
                z.T @ z + 10 * np.eye(len(FACTORS)), z.T @ (labels - labels.mean())
            )
            intercept = labels.mean()
            if t < len(days) - 1:
                folds.append(
                    {
                        "trainedThrough": days[t],
                        "start": days[t + 1],
                        "end": days[min(len(days) - 1, t + 20)],
                        "samples": len(labels),
                    }
                )
        contribution = (x[t] - center) / scale * weights * beta
        forecast = intercept + contribution.sum()
        if strategy == "ridge":
            score = forecast
        elif strategy == "blend":
            score = np.dot(x[t], weights) / max(
                np.abs(weights[available[t]]).sum(), 1e-8
            )
        elif strategy == "crossover":
            score = prices[t - 4 : t + 1].mean() / prices[t - 19 : t + 1].mean() - 1
        else:
            score = x[t, int(strategy == "reversal")]
        # Only a return forecast can be compared to a threshold expressed in bps.
        signal = (
            "Up"
            if score > threshold * (strategy == "ridge")
            else ("Down" if score < -threshold * (strategy == "ridge") else "Flat")
        )
        if t == len(days) - 1:
            break
        entry = bars[t + 1, 0] * (1 + slip)
        exit_price = prices[t + 1] * (1 - slip)
        units = (
            math.floor(cash / (entry * (1 + broker + taxes))) if signal == "Up" else 0
        )
        turnover = units * (entry + exit_price)
        pnl = units * (exit_price - entry) - turnover * (broker + taxes)
        notional = units * bars[t + 1, 0]
        attributed += contribution * notional
        baseline += intercept * notional
        residual += (y[t] - forecast) * notional
        returns.append(pnl / cash)
        cash += pnl
        log.append(
            {
                "asOf": days[t],
                "session": days[t + 1],
                "signal": signal,
                "forecast": forecast,
                "actual": y[t],
                "regime": regimes[t],
                "hit": bool(np.sign(y[t]) == np.sign(score))
                if signal != "Flat"
                else None,
                "units": units,
                "entry": entry if units else None,
                "exit": exit_price if units else None,
                "brokerage": turnover * broker,
                "tax": turnover * taxes,
                "slippage": units * slip * (bars[t + 1, 0] + prices[t + 1]),
                "pnl": pnl,
                "equity": cash,
            }
        )
    stats, _, dd = risk(np.array(returns))
    benchmark_curve = market[first:, 1] / market[first, 1]
    bench_stats = risk(np.diff(benchmark_curve) / benchmark_curve[:-1])[0]
    trades = np.array([r["pnl"] for r in log if r["units"]])
    hits = [r["hit"] for r in log if r["hit"] is not None]
    stats.update(
        trades=len(trades),
        winRate=ratio(sum(trades > 0), len(trades)),
        profitFactor=ratio(trades[trades > 0].sum(), -trades[trades < 0].sum()),
        accuracy=ratio(sum(hits), len(hits)),
        signals=len(hits),
        costs=sum(r["brokerage"] + r["tax"] + r["slippage"] for r in log),
    )
    for row, b, draw in zip(log, benchmark_curve[1:], dd[1:]):
        row.update(benchmark=capital * b, drawdown=draw)
    drivers = []
    for j, name in enumerate(FACTORS):
        use = available[20:-1, j]
        a, b = x[20:-1, j][use], y[20:][use]
        ic = (
            np.corrcoef(a, b)[0, 1]
            if len(a) > 2 and a.std() > 1e-10 and b.std() > 1e-10
            else None
        )
        drivers.append(
            {
                "factor": name,
                "observations": len(a),
                "ic": ic,
                "score": x[-1, j] if available[-1, j] else None,
                "weight": weights[j],
                "coefficient": beta[j],
                "contribution": contribution[j],
                "attributed": attributed[j],
            }
        )
    return {
        "version": VERSION,
        "stats": stats,
        "benchmarkStats": bench_stats,
        "latest": {
            "asOf": days[-1],
            "signal": signal,
            "regime": regimes[-1],
            "forecast": forecast,
            "intercept": intercept,
            "close": prices[-1],
        },
        "folds": folds,
        "log": log,
        "drivers": drivers,
        "attribution": {
            "intercept": baseline,
            "residual": residual,
            "costs": -stats["costs"],
            "net": cash - capital,
        },
        "events": event_study(days, prices, market[:, 1], data.get("events", [])),
    }


def optimize(returns, method, rf):
    cov = np.cov(returns.T) * YEAR
    mu = returns.mean(axis=0) * YEAR
    size = len(mu)
    start = np.full(size, 1 / size)
    if method == "equal":
        return start
    if method not in ("sharpe", "variance"):
        raise ValueError("Unknown allocation objective.")

    def objective(w):
        variance = max(w @ cov @ w, 1e-14)
        return (
            variance * 100
            if method == "variance"
            else -(w @ mu - rf) / np.sqrt(variance)
        )

    if method == "sharpe" and max(mu) <= rf:
        # With nonpositive excess returns the best single-asset Sharpe is an upper bound.
        return min(np.eye(size), key=objective)
    fit = minimize(
        objective,
        start,
        method="SLSQP",
        bounds=[(0, 1)] * size,
        constraints={"type": "eq", "fun": lambda w: w.sum() - 1},
        options={"ftol": 1e-10, "maxiter": 300},
    )
    if not fit.success:
        raise ValueError(
            "Optimizer did not converge. Try equal weights or a longer sample."
        )
    return fit.x / fit.x.sum()


def portfolio(data):
    days, books = aligned(data["series"])
    symbols = list(books)
    if len(symbols) < 2:
        raise ValueError("Include at least two different symbols.")
    prices = np.column_stack([bars[:, 1] for bars in books.values()])
    returns = np.diff(prices, axis=0) / prices[:-1]
    method = data.get("method", "variance")
    rf = number(data.get("rf", 0), -10, 100) / 100
    period = int(number(data.get("period", 21), 5, 252))
    capital = number(data.get("capital", 100000), 1, 1e10)
    current = np.array([number(data.get("current", {}).get(s, 1), 0) for s in symbols])
    if not current.sum():
        raise ValueError("Current weights must have a positive total.")
    current /= current.sum()
    target = optimize(returns, method, rf)
    cov = np.cov(returns.T)
    risk_parts = target * (cov @ target)
    exposure = {}
    allocation = []
    for i, s in enumerate(symbols):
        group = str(data.get("groups", {}).get(s, "Unclassified"))[:70]
        exposure[group] = exposure.get(group, 0) + target[i]
        allocation.append(
            {
                "symbol": s,
                "group": group,
                "current": current[i],
                "weight": target[i],
                "change": target[i] - current[i],
                "rebalance": (target[i] - current[i]) * capital,
                "riskShare": ratio(risk_parts[i], risk_parts.sum()),
            }
        )
    daily, rebalances = [], []
    for i in range(60, len(returns)):
        if (i - 60) % period == 0:
            w = optimize(returns[:i], method, rf)
            rebalances.append({"asOf": days[i], "weights": w.tolist()})
        daily.append(w @ returns[i])
        w = w * (1 + returns[i]) / (1 + daily[-1])
    stats, wealth, dd = risk(np.array(daily), rf)
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.corrcoef(returns.T)
    return {
        "version": VERSION,
        "days": days[60:],
        "equity": (wealth * capital).tolist(),
        "drawdown": dd.tolist(),
        "stats": stats,
        "allocation": allocation,
        "exposure": exposure,
        "correlation": [
            [float(x) if math.isfinite(x) else None for x in r] for r in corr
        ],
        "rebalances": rebalances,
    }
