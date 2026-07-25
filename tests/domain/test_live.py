"""Live Runtime tests — the wall-clock driver as a faithful peer of the backtest (doc 01 §4.13).

These prove the Live Runtime drives the identical protected core the Backtesting Engine
drives, differing only in the two deliberate places (a live clock with a freshness guard,
and no backtest-only settlement invariant). The headline properties: tick-for-tick parity
with a backtest over the same instants, an unbypassable risk gate, kill-switch obedience, a
stale-clock fail-safe halt, pre-flight broker readiness, no-lookahead observation, and
multi-strategy netting through the shared machinery. Time is a fake, injected clock, so the
suite is deterministic with no wall-clock sleeping.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.domain.allocation import EqualAllocation
from algroww.domain.backtesting import BacktestingEngine
from algroww.domain.live import LiveRuntime, MultiStrategyLiveRuntime, TickReport
from algroww.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioEngine,
    WeightedConstructor,
)
from algroww.domain.risk import KillSwitch, MaxPositionValueRule, RiskEngine
from algroww.domain.strategy import BuyAndHoldStrategy, Intent, Observation, Strategy
from algroww.execution.broker import BrokerCapabilities, Fill, Order, SimulatedBroker
from algroww.foundation.core.clock import SimulatedClock
from algroww.foundation.core.errors import BrokerAuthError, ClockError
from algroww.foundation.core.identifiers import StrategyId, Symbol

_SYM = Symbol("INFY")
_A = Symbol("AAA")
_B = Symbol("BBB")
_S1 = StrategyId("s1")
_S2 = StrategyId("s2")
_OPENS = {1: "100", 2: "102", 3: "104"}
_CLOSE = "200"
_CAPITAL = Decimal(200_000)  # / 200 -> a clean 1000-share target
_INSTANTS = [datetime(2024, 1, day, 15, 30, tzinfo=UTC) for day in (1, 2, 3)]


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


def _market_data(*symbols: Symbol) -> InMemoryMarketData:
    return InMemoryMarketData([_bar(sym, day) for sym in symbols for day in (1, 2, 3)])


class _FakeLiveClock:
    """A deterministic stand-in for a live wall clock (now + freshness guard)."""

    def __init__(self, *, synced: bool = True) -> None:
        self._now = _INSTANTS[0]
        self._synced = synced
        self.sync_checks = 0

    def set(self, moment: datetime) -> None:
        self._now = moment

    def desync(self) -> None:
        self._synced = False

    def now(self) -> datetime:
        return self._now

    def assert_synced(self) -> None:
        self.sync_checks += 1
        if not self._synced:
            raise ClockError("live clock source is stale")


def _wired(
    strategy: Strategy,
    *,
    risk: RiskEngine | None = None,
    broker: SimulatedBroker | None = None,
) -> tuple[_FakeLiveClock, LiveRuntime]:
    data = _market_data(_SYM)
    clock = _FakeLiveClock()
    runtime = LiveRuntime(
        clock=clock,
        market_data=data,
        strategy=strategy,
        portfolio=PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor()),
        risk=risk if risk is not None else RiskEngine(),
        broker=broker if broker is not None else SimulatedBroker(data),
        universe=[_SYM],
    )
    return clock, runtime


def _drive(
    clock: _FakeLiveClock, runtime: LiveRuntime, instants: Sequence[datetime]
) -> list[TickReport]:
    reports: list[TickReport] = []
    for k in instants:
        clock.set(k)
        reports.append(runtime.tick())
    return reports


# --- 1. Parity: the live driver equals the backtest over the same instants ---
def test_live_ticks_reproduce_the_backtest_fills_and_equity() -> None:
    # Driven at the identical instants with identical wiring, the wall-clock runtime
    # produces the same fills and the same marked-to-market equity as the simulated-clock
    # engine. Parity between research and production is the whole point (doc 01 §10).
    data = _market_data(_SYM)
    backtest = BacktestingEngine(
        clock=SimulatedClock(_INSTANTS[0]),
        calendar=_INSTANTS,
        market_data=data,
        strategy=BuyAndHoldStrategy(_SYM),
        portfolio=PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor()),
        risk=RiskEngine(),
        broker=SimulatedBroker(data),
        universe=[_SYM],
    ).run()

    clock, runtime = _wired(BuyAndHoldStrategy(_SYM))
    _drive(clock, runtime, _INSTANTS)

    assert list(runtime.fills) == list(backtest.fills)
    assert list(runtime.equity_points) == list(backtest.equity_points)


def test_live_settles_a_next_open_fill_on_the_following_tick() -> None:
    # Buy-and-hold decides 1000 shares at the first tick; the order fills at the next
    # session open and is settled at the second tick, exactly as decide-on-close /
    # fill-at-next-open prescribes — the same overnight gap the backtest carries.
    clock, runtime = _wired(BuyAndHoldStrategy(_SYM))
    first, second, _third = _drive(clock, runtime, _INSTANTS)

    assert first.fills == ()  # nothing has filled yet at the first tick
    assert len(second.fills) == 1
    assert second.fills[0].quantity == 1000
    assert second.fills[0].price == Decimal(_OPENS[2])
    assert dict(runtime.positions()) == {_SYM: 1000}


# --- 2. No-lookahead --------------------------------------------------------
class _RecordingStrategy:
    def __init__(self) -> None:
        self.seen: list[Observation] = []

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent:
        self.seen.append(observation)
        return Intent(target_weights={})


def test_live_strategy_never_observes_a_future_bar() -> None:
    strategy = _RecordingStrategy()
    clock, runtime = _wired(strategy)
    _drive(clock, runtime, _INSTANTS)

    assert len(strategy.seen) == len(_INSTANTS)
    for observation in strategy.seen:
        for bar in observation.bars.values():
            assert bar.knowledge_time <= observation.as_of


# --- 3. Risk gate is unbypassable ------------------------------------------
def test_live_rejecting_risk_engine_prevents_every_fill() -> None:
    guarded = RiskEngine(rules=[MaxPositionValueRule(max_value=Decimal(1))])
    clock, runtime = _wired(BuyAndHoldStrategy(_SYM), risk=guarded)
    reports = _drive(clock, runtime, _INSTANTS)

    assert runtime.fills == ()
    assert runtime.rejections  # refusals are recorded as data, not raised
    assert all(report.rejection is not None for report in reports)
    assert all(report.execution is None for report in reports)


# --- 4. Kill-switch obedience ----------------------------------------------
def test_live_tripped_kill_switch_stops_trading() -> None:
    # A tripped kill-switch makes the independent Risk gate refuse every target, so no
    # order is routed. Execution also obeys the switch independently (unit-tested
    # elsewhere); here the integrated path halts trading via the gate (doc 05 §5.5).
    switch = KillSwitch()
    switch.trip("manual halt")
    guarded = RiskEngine(kill_switch=switch)
    clock, runtime = _wired(BuyAndHoldStrategy(_SYM), risk=guarded)
    reports = _drive(clock, runtime, _INSTANTS)

    assert runtime.fills == ()
    assert all(report.rejection is not None for report in reports)


# --- 5. Stale clock is a fail-safe halt before any action ------------------
def test_live_tick_halts_before_acting_on_a_stale_clock() -> None:
    clock, runtime = _wired(BuyAndHoldStrategy(_SYM))
    clock.desync()
    with pytest.raises(ClockError):
        runtime.tick()
    # Nothing happened: no fills settled, no equity recorded, no order placed.
    assert runtime.fills == ()
    assert runtime.equity_points == ()
    assert dict(runtime.positions()) == {}


# --- 6. Pre-flight guards clock freshness and broker readiness -------------
class _UnreadyBroker:
    """A broker whose position query fails — e.g. an unauthenticated/stale-token venue."""

    @property
    def capabilities(self) -> BrokerCapabilities:
        return BrokerCapabilities()

    def submit(self, order: Order, submitted_at: datetime) -> None:  # pragma: no cover
        raise AssertionError("pre-flight must halt before any order is submitted")

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]:  # pragma: no cover
        return ()

    def positions(self) -> Mapping[Symbol, int]:
        raise BrokerAuthError("access token expired; pre-market refresh failed")

    def has_pending(self) -> bool:  # pragma: no cover
        return False

    def unfilled(self) -> Sequence[Order]:  # pragma: no cover
        return ()


def test_preflight_passes_on_a_ready_broker_and_synced_clock() -> None:
    clock, runtime = _wired(BuyAndHoldStrategy(_SYM))
    runtime.preflight()  # does not raise
    assert clock.sync_checks == 1


def test_preflight_halts_on_a_stale_clock() -> None:
    clock, runtime = _wired(BuyAndHoldStrategy(_SYM))
    clock.desync()
    with pytest.raises(ClockError):
        runtime.preflight()


def test_preflight_halts_when_the_broker_is_unauthenticated() -> None:
    # The pre-market token refresh failing surfaces as a BrokerAuthError from the
    # readiness probe; the session must not begin ticking (doc 06 §5.2).
    data = _market_data(_SYM)
    runtime = LiveRuntime(
        clock=_FakeLiveClock(),
        market_data=data,
        strategy=BuyAndHoldStrategy(_SYM),
        portfolio=PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor()),
        risk=RiskEngine(),
        broker=_UnreadyBroker(),
        universe=[_SYM],
    )
    with pytest.raises(BrokerAuthError):
        runtime.preflight()


# --- 7. No settlement invariant: a pending order does not halt the runtime --
class _NeverFillingBroker:
    def __init__(self) -> None:
        self._orders: list[Order] = []

    @property
    def capabilities(self) -> BrokerCapabilities:
        return BrokerCapabilities()

    def submit(self, order: Order, submitted_at: datetime) -> None:
        self._orders.append(order)

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]:
        return ()

    def positions(self) -> Mapping[Symbol, int]:
        return {}

    def has_pending(self) -> bool:
        return bool(self._orders)

    def unfilled(self) -> Sequence[Order]:
        return tuple(self._orders)


def test_live_does_not_assert_the_backtest_settlement_invariant() -> None:
    # Unlike the backtest driver (which raises if an order is still pending at the next
    # decision), the live runtime tolerates an order pending across ticks: real fills are
    # asynchronous, and the target-vs-actual diff self-corrects (doc 06 §4.2).
    data = _market_data(_SYM)
    clock = _FakeLiveClock()
    runtime = LiveRuntime(
        clock=clock,
        market_data=data,
        strategy=BuyAndHoldStrategy(_SYM),
        portfolio=PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor()),
        risk=RiskEngine(),
        broker=_NeverFillingBroker(),
        universe=[_SYM],
    )
    # Two ticks with an order left pending across them must not raise.
    reports = _drive(clock, runtime, _INSTANTS[:2])
    assert len(reports) == 2
    assert runtime.fills == ()


# --- 8. Multi-strategy live netting through the shared machinery ------------
def test_multi_strategy_live_nets_two_strategies_into_one_book() -> None:
    data = _market_data(_A, _B)
    clock = _FakeLiveClock()
    runtime = MultiStrategyLiveRuntime(
        clock=clock,
        market_data=data,
        strategies={_S1: BuyAndHoldStrategy(_A), _S2: BuyAndHoldStrategy(_A)},
        portfolio=MultiStrategyPortfolioEngine(
            capital=Decimal(400_000),
            allocation=EqualAllocation(),
            constructor=WeightedConstructor(),
        ),
        risk=RiskEngine(),
        broker=SimulatedBroker(data),
        universe=[_A, _B],
    )
    # Both strategies fully long AAA; each funded 200000 at close 200 -> 1000 shares
    # each, netted to 2000 in one book, filled once at the second tick's open.
    for k in _INSTANTS:
        clock.set(k)
        runtime.tick()

    assert dict(runtime.positions()) == {_A: 2000}
