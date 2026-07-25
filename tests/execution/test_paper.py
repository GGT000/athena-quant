"""Paper-adapter tests beyond the shared contract suite (doc 06 §5.3; ADR-0005).

The shared broker contract suite (``test_broker_contract.py``) already pins the paper
adapter to the identical submit/fill/positions/pending lifecycle every adapter obeys.
These tests assert the *paper-specific* guarantees: that paper reuses the Simulated
Broker's fill machinery so research and paper agree fill-for-fill (parity by
construction), that it carries the same decide-on-close / fill-at-next-open overnight gap
rather than filling optimistically at the decision price, and that it forwards the
versioned cost/slippage model identities a paper run record needs.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.execution.broker import Order, OrderSide, SimulatedBroker
from algroww.execution.costs import FixedBpsSlippage, StatutoryCostModel
from algroww.execution.paper import PaperBroker
from algroww.execution.primitives import Segment
from algroww.foundation.core.identifiers import Symbol

_SYM = Symbol("INFY")


def _bars() -> list[Bar]:
    def _bar(day: int, *, open_: str, close_: str) -> Bar:
        return Bar(
            symbol=_SYM,
            session=date(2024, 1, day),
            open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
            close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
            open=Decimal(open_),
            high=Decimal("999"),
            low=Decimal("1"),
            close=Decimal(close_),
            volume=1000,
        )

    return [_bar(1, open_="100", close_="150"), _bar(2, open_="102", close_="160")]


def test_paper_fill_matches_the_simulated_core_fill_for_fill() -> None:
    # Parity by construction (doc 06 §5.3): identical feed + models -> identical fills, so
    # a strategy promoted from research to paper trades through the same mechanics.
    slippage = FixedBpsSlippage(bps=Decimal(25))
    submit_at = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)
    poll_at = datetime(2024, 1, 2, 10, 0, tzinfo=UTC)

    sim = SimulatedBroker(InMemoryMarketData(_bars()), slippage=slippage)
    paper = PaperBroker(InMemoryMarketData(_bars()), slippage=slippage)
    order = Order(_SYM, OrderSide.BUY, 10)
    sim.submit(order, submit_at)
    paper.submit(order, submit_at)

    sim_fills = list(sim.execute_pending(as_of=poll_at))
    paper_fills = list(paper.execute_pending(as_of=poll_at))
    assert [(f.symbol, f.side, f.quantity, f.price) for f in paper_fills] == [
        (f.symbol, f.side, f.quantity, f.price) for f in sim_fills
    ]


def test_paper_fills_at_next_open_not_at_the_decision_close() -> None:
    # Paper keeps the overnight execution gap (doc 03 §4.2): a BUY decided at the day-1
    # close (150) fills at the day-2 *open* (102), never at the close it was decided on.
    paper = PaperBroker(InMemoryMarketData(_bars()))
    paper.submit(Order(_SYM, OrderSide.BUY, 5), datetime(2024, 1, 1, 15, 30, tzinfo=UTC))
    fills = list(paper.execute_pending(as_of=datetime(2024, 1, 2, 10, 0, tzinfo=UTC)))
    assert len(fills) == 1
    assert fills[0].price == Decimal("102")


def test_paper_forwards_versioned_model_identities_for_the_run_record() -> None:
    # A paper run record must capture which cost/slippage models priced its fills, exactly
    # like a backtest (doc 03 §10, §13). Paper forwards the versions from its core.
    slippage = FixedBpsSlippage(bps=Decimal(10))
    costs = StatutoryCostModel()
    paper = PaperBroker(InMemoryMarketData(_bars()), slippage=slippage, costs=costs)
    assert paper.slippage_version == slippage.version
    assert paper.cost_model_version == costs.version


def test_paper_stamps_statutory_charges_on_its_fills() -> None:
    # No real capital, but a realistic paper account still bears realistic costs so paper
    # P&L is honest: the statutory cost model is applied to the executed value.
    paper = PaperBroker(
        InMemoryMarketData(_bars()),
        costs=StatutoryCostModel(),
        segment=Segment.DELIVERY,
    )
    paper.submit(Order(_SYM, OrderSide.BUY, 100), datetime(2024, 1, 1, 15, 30, tzinfo=UTC))
    fills = list(paper.execute_pending(as_of=datetime(2024, 1, 2, 10, 0, tzinfo=UTC)))
    assert fills[0].charges.total > Decimal("0")
