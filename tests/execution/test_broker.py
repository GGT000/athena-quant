"""Simulated broker tests (docs 03/06): fill-at-next-open and deterministic slippage."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from athena.data.market_data import Bar, InMemoryMarketData
from athena.execution.broker import Fill, Order, OrderSide, SimulatedBroker
from athena.foundation.core.identifiers import Symbol

_SYM = Symbol("INFY")


def _bar(day: int, *, open_: str, close: str) -> Bar:
    return Bar(
        symbol=_SYM,
        session=date(2024, 1, day),
        open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
        close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
        open=Decimal(open_),
        high=Decimal("999"),
        low=Decimal("1"),
        close=Decimal(close),
        volume=1000,
    )


def _data() -> InMemoryMarketData:
    return InMemoryMarketData(
        [
            _bar(1, open_="100", close="150"),
            _bar(2, open_="102", close="160"),
        ]
    )


def test_order_decided_at_close_fills_at_next_open() -> None:
    broker = SimulatedBroker(_data())
    close_1 = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)
    broker.submit(Order(_SYM, OrderSide.BUY, 10), submitted_at=close_1)
    # Reaching session 2, the order fills at session 2's OPEN (102), never at
    # session 1's close (150) that the decision was based on.
    fills = broker.execute_pending(as_of=datetime(2024, 1, 2, 15, 30, tzinfo=UTC))
    assert list(fills) == [
        Fill(
            symbol=_SYM,
            side=OrderSide.BUY,
            quantity=10,
            price=Decimal("102"),
            fill_time=datetime(2024, 1, 2, 9, 15, tzinfo=UTC),
        )
    ]


def test_pending_order_does_not_fill_before_its_opportunity() -> None:
    broker = SimulatedBroker(_data())
    close_1 = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)
    broker.submit(Order(_SYM, OrderSide.BUY, 10), submitted_at=close_1)
    # Still on session 1 (before session 2 opens): no feasible fill yet.
    assert list(broker.execute_pending(as_of=datetime(2024, 1, 1, 16, tzinfo=UTC))) == []
    # It fills once session 2 has opened.
    later = broker.execute_pending(as_of=datetime(2024, 1, 2, 10, tzinfo=UTC))
    assert len(list(later)) == 1


def test_a_filled_order_is_not_filled_again() -> None:
    broker = SimulatedBroker(_data())
    broker.submit(
        Order(_SYM, OrderSide.BUY, 10),
        submitted_at=datetime(2024, 1, 1, 15, 30, tzinfo=UTC),
    )
    first = broker.execute_pending(as_of=datetime(2024, 1, 2, 15, 30, tzinfo=UTC))
    assert len(list(first)) == 1
    second = broker.execute_pending(as_of=datetime(2024, 1, 2, 15, 30, tzinfo=UTC))
    assert list(second) == []


def test_order_after_last_session_never_fills() -> None:
    broker = SimulatedBroker(_data())
    broker.submit(
        Order(_SYM, OrderSide.SELL, 5),
        submitted_at=datetime(2024, 1, 2, 15, 30, tzinfo=UTC),
    )
    assert list(broker.execute_pending(as_of=datetime(2024, 1, 9, tzinfo=UTC))) == []


def test_slippage_moves_buys_up_and_sells_down() -> None:
    data = _data()
    submitted = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)
    reached = datetime(2024, 1, 2, 15, 30, tzinfo=UTC)

    buy_broker = SimulatedBroker(data, slippage_bps=Decimal(100))  # 1%
    buy_broker.submit(Order(_SYM, OrderSide.BUY, 1), submitted_at=submitted)
    (buy_fill,) = list(buy_broker.execute_pending(as_of=reached))
    assert buy_fill.price == Decimal("103.02")  # 102 * 1.01

    sell_broker = SimulatedBroker(data, slippage_bps=Decimal(100))
    sell_broker.submit(Order(_SYM, OrderSide.SELL, 1), submitted_at=submitted)
    (sell_fill,) = list(sell_broker.execute_pending(as_of=reached))
    assert sell_fill.price == Decimal("100.98")  # 102 * 0.99
