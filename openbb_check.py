"""Offline integration check for the optional OpenBB environment."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "desk.settings")
os.environ.setdefault("DESK_DEV", "1")

import django

django.setup()

from openbb import obb

from desk import explorer, research
from desk.test_research import example


def main():
    sample = example()
    result = obb.deltadesk.backtest(payload=sample)
    assert len(result.to_dataframe()) == len(research.backtest(sample)["log"])
    assert obb.deltadesk.portfolio(payload=sample).results[0].symbol == "ABC"
    opt = {
        "spot": 100,
        "days": 30,
        "rows": [{"side": "CE", "strike": 100, "price": 5, "oi": 120}],
    }
    assert obb.deltadesk.options(payload=opt).results[0].delta > 0
    routes = explorer.commands()
    print(len(routes), "explorer routes")
    for route in [
        "/technical/sma",
        "/news/rss_providers",
        "/quantitative/summary",
        "/econometrics/summary_statistics",
    ]:
        params = explorer.describe(route)["fields"]["standard"]
        args = {
            p["name"]: {
                "data": sample["series"]["ABC"],
                "target": "close",
                "chart": True,
            }[p["name"]]
            for p in params
            if p["name"] in {"data", "target", "chart"}
        }
        response = explorer.run("query", {"route": route, "args": args})
        assert response["results"], route
        print(route, len(response["results"]))
    print("OpenBB integration passed")


if __name__ == "__main__":
    main()
