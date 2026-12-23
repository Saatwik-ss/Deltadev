"""European chain diagnostics and expiration P&L per unit of underlying."""

from math import erf, exp, log, pi, sqrt

from .research import number, ratio


def normal(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


def value(spot, strike, years, rate, sigma, sign):
    root = sqrt(years)
    d1 = (log(spot / strike) + (rate + sigma**2 / 2) * years) / (sigma * root)
    d2 = d1 - sigma * root
    discounted = strike * exp(-rate * years)
    density = exp(-(d1**2) / 2) / sqrt(2 * pi)
    delta = sign * normal(sign * d1)
    price = spot * delta - sign * discounted * normal(sign * d2)
    return price, {
        "iv": sigma,
        "delta": delta,
        "gamma": density / (spot * sigma * root),
        "vega": spot * density * root / 100,
        "theta": (
            -spot * density * sigma / (2 * root)
            - sign * rate * discounted * normal(sign * d2)
        )
        / 365,
    }


def implied(spot, strike, years, rate, price, sign):
    low, high = 0.00001, 5.0
    if (
        not value(spot, strike, years, rate, low, sign)[0]
        < price
        < value(spot, strike, years, rate, high, sign)[0]
    ):
        return dict.fromkeys(("iv", "delta", "gamma", "vega", "theta"))
    for _ in range(45):
        mid = (low + high) / 2
        model, greeks = value(spot, strike, years, rate, mid, sign)
        if model > price:
            high = mid
        else:
            low = mid
    return greeks


def analyze(data):
    spot = number(data["spot"], 0.001, 1e9)
    rate = number(data.get("rate", 0), -10, 100) / 100
    years = number(data["days"], 0.001, 3650) / 365
    rows = []
    oi = {"CE": 0, "PE": 0}
    if not 1 <= len(data["rows"]) <= 500:
        raise ValueError("Load a chain with 1 to 500 contracts.")
    for row in data["rows"]:
        side = row["side"]
        strike = number(row["strike"], 0.001, 1e9)
        premium = number(row["price"], 0)
        interest = number(row["oi"], 0)
        oi[side] += interest
        sign = 1 if side == "CE" else -1
        rows.append(
            {
                "side": side,
                "strike": strike,
                "price": premium,
                "oi": interest,
                **implied(spot, strike, years, rate, premium, sign),
            }
        )

    def intrinsic(row, s):
        return max(0, (s - row["strike"]) * (1 if row["side"] == "CE" else -1))

    strikes = sorted({r["strike"] for r in rows})
    pain = min(strikes, key=lambda s: sum(intrinsic(r, s) * r["oi"] for r in rows))
    legs = []
    amounts = data.get("legs", {})
    for i, row in enumerate(rows):
        qty = number(amounts.get(str(i), 0), -1000, 1000)
        if qty:
            legs.append((row, qty))
    grid = sorted(set(strikes + [spot * (0.9 + i / 500) for i in range(101)]))
    return {
        "rows": rows,
        "pcr": ratio(oi["PE"], oi["CE"]),
        "pain": pain if sum(oi.values()) else None,
        "oi": oi,
        "payoff": [
            [s, sum(q * (intrinsic(r, s) - r["price"]) for r, q in legs)] for s in grid
        ],
        "premium": sum(r["price"] * q for r, q in legs),
    }
