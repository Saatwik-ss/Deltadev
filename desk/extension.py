"""Optional OpenBB extension for the same pure functions used by the terminal."""

from openbb_core.app.model.obbject import OBBject
from openbb_core.app.router import Router
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field

from . import research, volatility

router = Router(prefix="", description="DeltaDesk read-only research.")


class Snapshot(QueryParams):
    """The input object from a DeltaDesk research export."""

    payload: dict = Field(
        description="Snapshot input, including original observations and settings."
    )


def report(result, key):
    rows = result.pop(key)
    return OBBject(results=[Data(**row) for row in rows], extra=result)


@router.command(methods=["POST"])
def backtest(params: Snapshot) -> OBBject[list[Data]]:
    """Replay a DeltaDesk daily strategy and return the out-of-sample session ledger."""
    return report(research.backtest(params.payload), "log")


@router.command(methods=["POST"])
def portfolio(params: Snapshot) -> OBBject[list[Data]]:
    """Optimize a DeltaDesk portfolio and return target allocations."""
    return report(research.portfolio(params.payload), "allocation")


@router.command(methods=["POST"])
def options(params: Snapshot) -> OBBject[list[Data]]:
    """Reprice a DeltaDesk option snapshot and return per-contract Greeks."""
    return report(volatility.analyze(params.payload), "rows")
