"""Run one paper-trading session against the live Upstox feed (doc 06 s5.3, ADR-0006).

Paper is live wiring minus real capital. This script observes the SAME live Upstox
market-data feed under a live clock, decides on completed daily bars, sizes the book against
real capital, passes the unbypassable Risk gate, and routes the approved target to a
``PaperBroker`` -- which simulates fills locally and places NOTHING on the exchange. It commits
no real capital and sends no order to the venue.

The day's Upstox token is read from the git-ignored login cache
(``.secrets/upstox_token.json``, written by ``scripts/upstox_login.py``); it is never a
command-line argument and never printed. Market data (historical candles) needs no token, but
the bootstrap resolves the ``broker_credentials`` reference as a fail-fast startup gate, so a
valid cached token must be present.

Fill timing is honest, not instant. A daily strategy decides on the last completed bar and
fills at the NEXT session's open (decide-on-close / fill-at-next-open, no lookahead). A session
run after today's close therefore ROUTES an order that stays pending until the next session's
open -- the tick report shows the order was *submitted*, not that it filled. That is correct
paper behaviour, not a failure.

Example::

    uv run python scripts/paper_trade.py
    uv run python scripts/paper_trade.py --capital 250000 --ticks 1
"""

from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from algroww.app.bootstrap import (
    UpstoxAppCredentials,
    UpstoxLiveWiring,
    build_upstox_session,
)
from algroww.domain.portfolio import PortfolioEngine, WeightedConstructor
from algroww.domain.risk import GrossExposureRule, MaxWeightRule, RiskEngine
from algroww.domain.strategy import BuyAndHoldStrategy
from algroww.execution.primitives import OrderSide
from algroww.execution.upstox_auth import FileTokenStore, load_valid_token
from algroww.foundation.config.loader import TomlConfigLoader
from algroww.foundation.config.models import BROKER_SECRET_REF
from algroww.foundation.config.secrets import MappingSecretResolver
from algroww.foundation.core.errors import AlgrowwError
from algroww.foundation.core.identifiers import Symbol

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOKEN_FILE = _REPO_ROOT / ".secrets" / "upstox_token.json"
_CONFIG_FILE = _REPO_ROOT / "config" / "paper.toml"
_SECRET_REF_NAME = "UPSTOX_ACCESS_TOKEN"

# The single demo instrument. INFY on the NSE cash segment; the instrument key is public
# reference data (not a secret) and was live-confirmed against the venue.
_SYMBOL = Symbol("INFY")
_INSTRUMENT_KEY = "NSE_EQ|INE009A01021"

# Only a short trailing window of history is needed to price the book and drive a
# buy-and-hold decision; bounding it keeps each live tick to a couple of candle windows
# instead of scanning decades. It never affects correctness, only fetch volume.
_HISTORY_START = date(2024, 1, 1)


class _ImmediateSchedule:
    """Fire up to ``ticks`` times at the current instant, then end -- a bounded demo cadence.

    Unlike ``DailyAfterCloseSchedule`` this does not wait for the next NSE close; it echoes back
    the ``after`` instant the runner already read from its clock, so the session ticks on demand.
    It is a verification/demo cadence, not a production one. Fills still obey fill-at-next-open,
    so repeated same-instant ticks route the same pending order rather than manufacturing a fill.
    """

    def __init__(self, ticks: int) -> None:
        self._remaining = ticks

    def next_tick(self, after: datetime) -> datetime | None:
        if self._remaining <= 0:
            return None
        self._remaining -= 1
        return after


class _NoWait:
    """A ``Sleeper`` that never blocks: the demo runs at once (fills still obey their own clock)."""

    def sleep_until(self, moment: datetime) -> None:
        return None


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one paper-trading session (no real capital).")
    parser.add_argument(
        "--capital",
        type=Decimal,
        default=Decimal("500000"),
        help="Notional capital the book is sized against (default: 500000).",
    )
    parser.add_argument(
        "--ticks",
        type=int,
        default=1,
        help="How many rebalance ticks to run at the current instant (default: 1).",
    )
    return parser.parse_args()


def _read_token() -> str:
    """Resolve the day's token from the git-ignored login cache, or fail loud."""
    try:
        return load_valid_token(FileTokenStore(_TOKEN_FILE), now=datetime.now(tz=UTC))
    except AlgrowwError as error:
        raise SystemExit(
            "no valid access token: run 'uv run python scripts/upstox_login.py' to obtain "
            f"one (see docs/RUNBOOK_PAPER_TRADING.md). Details: {error}"
        ) from error


def _build_wiring(capital: Decimal) -> UpstoxLiveWiring:
    """Assemble the pure research core plus Upstox reference data for the paper run."""
    portfolio = PortfolioEngine(capital=capital, constructor=WeightedConstructor(lot_size=1))
    # Two representative caps so the run exercises the risk gate rather than waving the target
    # through: no single name above 100% of gross, gross exposure at most 1x capital (no
    # leverage). A single-name buy-and-hold sits right at the concentration bound by design.
    risk = RiskEngine(
        rules=(
            MaxWeightRule(Decimal("1.0")),
            GrossExposureRule(Decimal("1.0")),
        )
    )
    return UpstoxLiveWiring(
        instrument_keys={_SYMBOL: _INSTRUMENT_KEY},
        app_credentials=UpstoxAppCredentials(api_key="paper"),
        portfolio=portfolio,
        risk=risk,
        universe=(_SYMBOL,),
        strategy=BuyAndHoldStrategy(_SYMBOL),
        history_start=_HISTORY_START,
    )


def _print_outcome(outcome: object) -> None:
    # ``outcome`` is a SessionOutcome; kept as ``object`` here only to avoid importing a type
    # this reporting helper does not otherwise need. Its attributes are read structurally.
    ticks = outcome.ticks
    halted = outcome.halted
    reports = outcome.reports

    print("\n=== Paper session complete ===")
    print(f"ticks run : {ticks}")
    print(f"halted    : {halted}")
    if halted:
        print(f"halt reason: {outcome.halt_reason}")

    for index, report in enumerate(reports, start=1):
        print(f"\n--- tick {index} @ {report.as_of.isoformat()} ---")
        fills = report.fills
        if fills:
            for fill in fills:
                print(
                    f"  FILLED   {fill.side.value:4} {fill.quantity} "
                    f"{fill.symbol.value} @ {fill.price}"
                )
        else:
            print("  no fills settled this tick")

        if report.rejection is not None:
            print(f"  REJECTED by risk gate: {report.rejection.verdict.reason}")
        elif report.execution is not None:
            submitted = report.execution.submitted
            if submitted:
                for order in submitted:
                    side = order.side.value if isinstance(order.side, OrderSide) else order.side
                    print(
                        f"  ROUTED   {side:4} {order.quantity} "
                        f"{order.symbol.value} (to paper broker)"
                    )
            else:
                print("  nothing to route: target already matches the book")
            for gap in report.execution.discrepancies:
                print(
                    f"  PENDING  {gap.symbol.value}: intended {gap.intended}, "
                    f"broker holds {gap.actual} (fills at next session open)"
                )

    print(
        "\nNo real capital was committed and no order reached the exchange. A routed order "
        "pends until the next NSE session's open (decide-on-close / fill-at-next-open)."
    )


def main() -> None:
    args = _parse_args()
    token = _read_token()
    resolver = MappingSecretResolver({_SECRET_REF_NAME: token})
    loader = TomlConfigLoader(_CONFIG_FILE)

    config = loader.load()
    if config.secret_refs.get(BROKER_SECRET_REF) != _SECRET_REF_NAME:
        raise SystemExit(
            f"config/paper.toml must map {BROKER_SECRET_REF} -> {_SECRET_REF_NAME} for this "
            "runner to inject the cached token."
        )

    wiring = _build_wiring(args.capital)
    session = build_upstox_session(
        loader=loader,
        wiring=wiring,
        secret_resolver=resolver,
        schedule=_ImmediateSchedule(ticks=args.ticks),
        sleeper=_NoWait(),
    )

    print(
        f"Running paper session: {args.ticks} tick(s), capital {args.capital}, "
        f"symbol {_SYMBOL.value}"
    )
    print("Mode: paper (PaperBroker, no real capital, no exchange order).")
    outcome = session.runner.run()
    _print_outcome(outcome)


if __name__ == "__main__":
    main()
