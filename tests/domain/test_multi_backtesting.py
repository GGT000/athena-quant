"""Multi-strategy backtest-driver tests (docs 03/05).

These prove that the many-strategy driver runs the *same* protected loop as the single-
strategy one: many concurrent strategies net into one book that is sized, gated by the same
independent Risk Engine, and routed under decide-on-close / fill-at-next-open. The headline
properties are end-to-end netting across strategies, an unbypassable risk gate on the netted
book, no-lookahead, and determinism.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.domain.allocation import EqualAllocation
from algroww.domain.backtesting import MultiStrategyBacktestingEngine
from algroww.domain.portfolio import MultiStrategyPortfolioEngine, WeightedConstructor
from algroww.domain.risk import GrossExposureRule, RiskEngine
from algroww.domain.strategy import BuyAndHoldStrategy, Intent, Observation, Strategy
from algroww.execution.broker import SimulatedBroker
from algroww.foundation.core.clock import SimulatedClock
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import StrategyId, Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")
_S1 = StrategyId("s1")
_S2 = StrategyId("s2")
_OPENS = {1: "100", 2: "102", 3: "104"}
_CLOSE = "200"
_CAPITAL = Decimal(400_000)
_CALENDAR = [datetime(2024, 1, day, 15, 30, tzinfo=UTC) for day in (1, 2, 3)]


def _bar(symbol: Symbol, day: int) -> Bar:
    return Bar(
        symbol=symbol,
        session=date(2024, 1, day),
        open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
        close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
        open=Decimal(_OPENS[day]),
        high=Decimal("999"),
        low=Decimal("1"),
        close=Decimal(_CLOSE),
        volume=1000,
    )


def _market_data() -> InMemoryMarketData:
    return InMemoryMarketData(
        [_bar(sym, day) for sym in (_A, _B) for day in (1, 2, 3)]
    )


def _engine(
    strategies: Mapping[StrategyId, Strategy],
    *,
    risk: RiskEngine | None = None,
) -> MultiStrategyBacktestingEngine:
    data = _market_data()
    return MultiStrategyBacktestingEngine(
        clock=SimulatedClock(_CALENDAR[0]),
        calendar=_CALENDAR,
        market_data=data,
        strategies=strategies,
        portfolio=MultiStrategyPortfolioEngine(
            capital=_CAPITAL,
            allocation=EqualAllocation(),
            constructor=WeightedConstructor(),
        ),
        risk=risk if risk is not None else RiskEngine(),
        broker=SimulatedBroker(data),
        universe=[_A, _B],
    )


def test_two_strategies_on_the_same_name_net_into_one_fill() -> None:
    # Both strategies fully long AAA; each funded 200000, priced at close 200 ->
    # 1000 shares each, netted to 2000 in one book, filled once at session 2 open.
    result = _engine(
        {_S1: BuyAndHoldStrategy(_A), _S2: BuyAndHoldStrategy(_A)}
    ).run()

    assert len(result.fills) == 1
    (fill,) = result.fills
    assert fill.symbol == _A
    assert fill.quantity == 2000
    assert fill.price == Decimal(_OPENS[2])


def test_two_strategies_on_different_names_produce_two_positions() -> None:
    result = _engine(
        {_S1: BuyAndHoldStrategy(_A), _S2: BuyAndHoldStrategy(_B)}
    ).run()

    filled = {fill.symbol: fill.quantity for fill in result.fills}
    # 200000 each / 200 -> 1000 shares of each name.
    assert filled == {_A: 1000, _B: 1000}


def test_risk_gate_rejects_the_netted_book_and_prevents_every_fill() -> None:
    # Netted gross is 2000 * 200 = 400000 = 1.0x capital. A 0.5x leverage cap rejects
    # the whole book -- proving the multi-strategy path is gated exactly like the
    # single one, on the *netted* target, with no fill escaping.
    guarded = RiskEngine(rules=[GrossExposureRule(max_gross_fraction=Decimal("0.5"))])
    result = _engine(
        {_S1: BuyAndHoldStrategy(_A), _S2: BuyAndHoldStrategy(_A)}, risk=guarded
    ).run()

    assert result.fills == ()
    assert result.rejections
    assert not result.rejections[0].verdict.is_approved


def test_multi_strategy_run_is_deterministic() -> None:
    first = _engine({_S1: BuyAndHoldStrategy(_A), _S2: BuyAndHoldStrategy(_B)}).run()
    second = _engine({_S1: BuyAndHoldStrategy(_A), _S2: BuyAndHoldStrategy(_B)}).run()
    assert first == second


class _RecordingStrategy:
    def __init__(self) -> None:
        self.seen: list[Observation] = []

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent:
        self.seen.append(observation)
        return Intent(target_weights={})


def test_no_strategy_ever_observes_a_future_bar() -> None:
    recorder = _RecordingStrategy()
    _engine({_S1: recorder, _S2: BuyAndHoldStrategy(_A)}).run()

    assert len(recorder.seen) == len(_CALENDAR)
    for observation in recorder.seen:
        for bar in observation.bars.values():
            assert bar.knowledge_time <= observation.as_of


def test_wired_strategies_are_the_ones_driven() -> None:
    s1 = BuyAndHoldStrategy(_A)
    s2 = BuyAndHoldStrategy(_B)
    engine = _engine({_S1: s1, _S2: s2})
    assert engine.strategies[_S1] is s1
    assert engine.strategies[_S2] is s2


def test_empty_strategy_set_is_rejected_at_construction() -> None:
    data = _market_data()

    with pytest.raises(ContractViolation):
        MultiStrategyBacktestingEngine(
            clock=SimulatedClock(_CALENDAR[0]),
            calendar=_CALENDAR,
            market_data=data,
            strategies={},
            portfolio=MultiStrategyPortfolioEngine(
                capital=_CAPITAL,
                allocation=EqualAllocation(),
                constructor=WeightedConstructor(),
            ),
            risk=RiskEngine(),
            broker=SimulatedBroker(data),
            universe=[_A, _B],
        )
