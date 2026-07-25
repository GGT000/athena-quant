"""Simulated broker tests (docs 03/06): fill-at-next-open and deterministic slippage."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.execution.broker import Fill, Order, OrderSide, SimulatedBroker
from algroww.execution.costs import FixedBpsSlippage, Segment, StatutoryCostModel
from algroww.foundation.core.identifiers import Symbol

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

    buy_broker = SimulatedBroker(data, slippage=FixedBpsSlippage(Decimal(100)))  # 1%
    buy_broker.submit(Order(_SYM, OrderSide.BUY, 1), submitted_at=submitted)
    (buy_fill,) = list(buy_broker.execute_pending(as_of=reached))
    assert buy_fill.price == Decimal("103.02")  # 102 * 1.01

    sell_broker = SimulatedBroker(data, slippage=FixedBpsSlippage(Decimal(100)))
    sell_broker.submit(Order(_SYM, OrderSide.SELL, 1), submitted_at=submitted)
    (sell_fill,) = list(sell_broker.execute_pending(as_of=reached))
    assert sell_fill.price == Decimal("100.98")  # 102 * 0.99


def test_default_broker_is_frictionless() -> None:
    # With no models injected the broker fills at the reference open with zero
    # charges — the isolate-the-timing baseline.
    broker = SimulatedBroker(_data())
    broker.submit(
        Order(_SYM, OrderSide.BUY, 10),
        submitted_at=datetime(2024, 1, 1, 15, 30, tzinfo=UTC),
    )
    (fill,) = list(broker.execute_pending(as_of=datetime(2024, 1, 2, 15, 30, tzinfo=UTC)))
    assert fill.price == Decimal("102")
    assert fill.charges.total == Decimal(0)


def test_statutory_costs_are_stamped_on_the_fill() -> None:
    # A realistic broker levies non-zero statutory charges on the executed value,
    # recorded on the fill itself (doc 03 §8).
    broker = SimulatedBroker(_data(), costs=StatutoryCostModel(), segment=Segment.DELIVERY)
    broker.submit(
        Order(_SYM, OrderSide.BUY, 100),
        submitted_at=datetime(2024, 1, 1, 15, 30, tzinfo=UTC),
    )
    (fill,) = list(broker.execute_pending(as_of=datetime(2024, 1, 2, 15, 30, tzinfo=UTC)))
    # Turnover 100 * 102 = 10_200; delivery STT is 0.1% -> 10.2, so total > 0.
    assert fill.charges.securities_transaction_tax == Decimal("10.2000")
    assert fill.charges.total > Decimal(0)


def test_broker_exposes_both_model_versions_for_the_run_record() -> None:
    # The run record captures which slippage *and* cost model produced fills, so a
    # backtest's cost assumptions are reproducible and named (doc 03 §10, §13).
    broker = SimulatedBroker(
        _data(),
        slippage=FixedBpsSlippage(Decimal(5)),
        costs=StatutoryCostModel(),
        segment=Segment.DELIVERY,
    )
    assert broker.slippage_version == "fixed-bps/5/1.0"
    assert broker.cost_model_version == "nse-cash-equity/2024.1"


def test_default_broker_reports_frictionless_versions() -> None:
    broker = SimulatedBroker(_data())
    assert broker.slippage_version == "no-slippage/1.0"


def test_positions_book_nets_buys_and_sells() -> None:
    # The Simulated Broker is the source of truth for actual holdings (doc 06 §6):
    # its position book nets fills as they settle, so the Execution Engine can diff a
    # target against broker-reported reality. A BUY then a partial SELL nets down.
    broker = SimulatedBroker(_data())
    broker.submit(Order(_SYM, OrderSide.BUY, 10), submitted_at=datetime(2024, 1, 1, 9, tzinfo=UTC))
    broker.execute_pending(as_of=datetime(2024, 1, 1, 10, tzinfo=UTC))  # fills at day-1 open
    assert dict(broker.positions()) == {_SYM: 10}
    broker.submit(Order(_SYM, OrderSide.SELL, 4), submitted_at=datetime(2024, 1, 1, 15, tzinfo=UTC))
    broker.execute_pending(as_of=datetime(2024, 1, 2, 10, tzinfo=UTC))  # fills at day-2 open
    assert dict(broker.positions()) == {_SYM: 6}


def test_positions_book_omits_a_symbol_traded_back_to_flat() -> None:
    # A position netted back to zero is omitted, not reported as a zero holding, so
    # the target-vs-actual diff stays minimal.
    broker = SimulatedBroker(_data())
    broker.submit(Order(_SYM, OrderSide.BUY, 5), submitted_at=datetime(2024, 1, 1, 9, tzinfo=UTC))
    broker.execute_pending(as_of=datetime(2024, 1, 1, 10, tzinfo=UTC))
    broker.submit(Order(_SYM, OrderSide.SELL, 5), submitted_at=datetime(2024, 1, 1, 15, tzinfo=UTC))
    broker.execute_pending(as_of=datetime(2024, 1, 2, 10, tzinfo=UTC))
    assert dict(broker.positions()) == {}
