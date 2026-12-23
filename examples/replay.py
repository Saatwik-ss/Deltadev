"""Replay an exported strategy, portfolio or option snapshot through the SDK."""

import argparse
import json
from pathlib import Path

from openbb import obb


def replay(path):
    file = json.loads(Path(path).read_text(encoding="utf8"))
    fn = {
        "backtest": obb.deltadesk.backtest,
        "portfolio": obb.deltadesk.portfolio,
        "options": obb.deltadesk.options,
    }[file["action"]]
    result = fn(payload=file["input"])
    return result.to_dataframe(), result.extra


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    args = parser.parse_args()
    frame, details = replay(args.snapshot)
    print(frame.tail().to_string())
    print(json.dumps(details.get("stats", {}), indent=2))
