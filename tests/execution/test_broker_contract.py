"""The shared broker contract-test suite (doc 06 §5.4, §10).

Every broker adapter — Simulated (doc 03), Paper, Upstox, and any future venue —
must pass this identical suite. That is what makes swapping or adding a broker safe:
each adapter behaves identically at the contract boundary, so the Simulated Broker's
behaviour in research faithfully predicts a live adapter's behaviour at the contract
level (doc 06 §5.4). The suite is expressed once and parametrised over an adapter
*case builder*; a new adapter is added by appending one builder to
``_ADAPTER_BUILDERS`` — the assertions below then bind it to the same shape.

Each case is primed so a single known BUY order flows through the whole lifecycle:
it is pending before its fill opportunity, fills exactly once at that opportunity, and
the fill is reflected in the broker's authoritative ``positions`` book (doc 06 §6). The
suite deliberately reasons only in contract terms — submit / execute_pending /
positions / has_pending / unfilled / capabilities — never in any adapter's internals.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from athena.data.market_data import Bar, InMemoryMarketData
from athena.execution.broker import Broker, BrokerCapabilities, Order, OrderSide, SimulatedBroker
from athena.foundation.core.identifiers import Symbol

_SYM = Symbol("INFY")


@dataclass(frozen=True)
class BrokerContractCase:
    """One adapter primed to fill a single known BUY through its whole lifecycle."""

    name: str
    broker: Broker
    symbol: Symbol
    buy_quantity: int
    submit_at: datetime
    before_fill: datetime  # execute_pending here: the order is still pending
    at_fill: datetime  # execute_pending here: the order fills exactly once


# --- Adapter case builders (append a new adapter here) ----------------------
def _simulated_case() -> BrokerContractCase:
    def _bar(day: int, *, open_: str) -> Bar:
        return Bar(
            symbol=_SYM,
            session=date(2024, 1, day),
            open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
            close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
            open=Decimal(open_),
            high=Decimal("999"),
            low=Decimal("1"),
            close=Decimal("150"),
            volume=1000,
        )

    broker = SimulatedBroker(InMemoryMarketData([_bar(1, open_="100"), _bar(2, open_="102")]))
    return BrokerContractCase(
        name="simulated",
        broker=broker,
        symbol=_SYM,
        buy_quantity=10,
        submit_at=datetime(2024, 1, 1, 15, 30, tzinfo=UTC),
        before_fill=datetime(2024, 1, 1, 16, 0, tzinfo=UTC),
        at_fill=datetime(2024, 1, 2, 10, 0, tzinfo=UTC),
    )


_ADAPTER_BUILDERS: list[Callable[[], BrokerContractCase]] = [_simulated_case]
_IDS = [builder().name for builder in _ADAPTER_BUILDERS]


@pytest.fixture(params=_ADAPTER_BUILDERS, ids=_IDS)
def case(request: pytest.FixtureRequest) -> BrokerContractCase:
    build: Callable[[], BrokerContractCase] = request.param
    return build()


# --- Contract invariants every adapter must satisfy -------------------------
def test_adapter_declares_capabilities(case: BrokerContractCase) -> None:
    # Every adapter declares its capability set (ADR-0001); a minimal adapter
    # advertises none of the richer features, and the core assumes none.
    caps = case.broker.capabilities
    assert isinstance(caps, BrokerCapabilities)


def test_a_fresh_broker_holds_no_positions(case: BrokerContractCase) -> None:
    assert dict(case.broker.positions()) == {}
    assert case.broker.has_pending() is False
    assert tuple(case.broker.unfilled()) == ()


def test_order_is_pending_before_its_fill_opportunity(case: BrokerContractCase) -> None:
    case.broker.submit(Order(case.symbol, OrderSide.BUY, case.buy_quantity), case.submit_at)
    # No feasible fill yet: the order is outstanding and holds no position.
    assert list(case.broker.execute_pending(as_of=case.before_fill)) == []
    assert case.broker.has_pending() is True
    assert [order.symbol for order in case.broker.unfilled()] == [case.symbol]
    assert dict(case.broker.positions()) == {}


def test_fill_settles_and_updates_the_position_book(case: BrokerContractCase) -> None:
    # The broker is the source of truth for actual holdings (doc 06 §6): once the
    # order fills, it is no longer pending and the reported position reflects it.
    case.broker.submit(Order(case.symbol, OrderSide.BUY, case.buy_quantity), case.submit_at)
    fills = list(case.broker.execute_pending(as_of=case.at_fill))
    assert len(fills) == 1
    fill = fills[0]
    assert fill.symbol == case.symbol
    assert fill.side is OrderSide.BUY
    assert fill.quantity == case.buy_quantity
    assert case.broker.has_pending() is False
    assert tuple(case.broker.unfilled()) == ()
    assert dict(case.broker.positions()) == {case.symbol: case.buy_quantity}


def test_a_filled_order_is_not_refilled(case: BrokerContractCase) -> None:
    case.broker.submit(Order(case.symbol, OrderSide.BUY, case.buy_quantity), case.submit_at)
    assert len(list(case.broker.execute_pending(as_of=case.at_fill))) == 1
    # Polling again yields nothing new and does not double the position.
    assert list(case.broker.execute_pending(as_of=case.at_fill)) == []
    assert dict(case.broker.positions()) == {case.symbol: case.buy_quantity}


@pytest.mark.parametrize("build", _ADAPTER_BUILDERS, ids=_IDS)
def test_identical_inputs_yield_identical_fills(
    build: Callable[[], BrokerContractCase],
) -> None:
    # Determinism at the boundary (doc 06 §10): two fresh adapters fed the identical
    # order and the identical poll instant produce the identical fill sequence.
    def _run() -> list[tuple[Symbol, OrderSide, int, Decimal]]:
        c = build()
        c.broker.submit(Order(c.symbol, OrderSide.BUY, c.buy_quantity), c.submit_at)
        return [
            (f.symbol, f.side, f.quantity, f.price)
            for f in c.broker.execute_pending(as_of=c.at_fill)
        ]

    assert _run() == _run()
