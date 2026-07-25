"""Headline backtesting-slice tests (docs 01/03/04).

These assert the four properties the vertical slice exists to prove, at the *driver*
level rather than the clock level: research/production parity is a wiring decision, the
strategy cannot see the future, decisions and executions are structurally separated, and
runs are deterministic.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.domain.backtesting import BacktestingEngine
from algroww.domain.portfolio import PortfolioEngine, WeightedConstructor
from algroww.domain.risk import MaxPositionValueRule, RiskEngine, SectorConcentrationRule
from algroww.domain.strategy import BuyAndHoldStrategy, Intent, Observation, Strategy
from algroww.execution.broker import BrokerCapabilities, Fill, Order, OrderSide, SimulatedBroker
from algroww.foundation.composition import Application, CompositionRoot
from algroww.foundation.config.loader import MappingConfigLoader
from algroww.foundation.core.clock import SimulatedClock
from algroww.foundation.core.errors import ConfigurationError, ContractViolation
from algroww.foundation.core.identifiers import Symbol

_SYM = Symbol("INFY")
_BACKTEST_CONFIG = {
    "run_mode": "backtest",
    "environment": "dev",
    "random_seed": 1,
    "simulation_start": "2024-01-01T09:15:00+00:00",
}
# Opens vary (to distinguish a next-open fill from the close it was decided on);
# closes are held constant so a full-weight target is a constant *share* count —
# buy-and-hold buys once and does not churn on price alone.
_OPENS = {1: "100", 2: "102", 3: "104"}
_CLOSE = "200"
_CAPITAL = Decimal(200_000)  # / 200 -> a clean 1000-share target
_CALENDAR = [datetime(2024, 1, day, 15, 30, tzinfo=UTC) for day in (1, 2, 3)]


def _bar(day: int) -> Bar:
    return Bar(
        symbol=_SYM,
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
    return InMemoryMarketData([_bar(1), _bar(2), _bar(3)])


def _build_app(strategy: Strategy, risk: RiskEngine | None = None) -> Application:
    data = _market_data()
    return CompositionRoot(
        MappingConfigLoader(_BACKTEST_CONFIG),
        market_data=data,
        broker=SimulatedBroker(data),
        strategy=strategy,
        portfolio=PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor()),
        # A permissive (empty-rules) engine by default: still a real gate every
        # target passes through, but one that approves — so the parity, no-lookahead
        # and separation tests observe the unguarded routing behaviour.
        risk=risk if risk is not None else RiskEngine(),
        universe=[_SYM],
        calendar=_CALENDAR,
    ).build()


def _driver(app: Application) -> BacktestingEngine:
    assert isinstance(app.driver, BacktestingEngine)
    return app.driver


# --- 1. Parity / mode-is-wiring --------------------------------------------
def test_backtest_driver_is_purely_a_wiring_decision() -> None:
    strategy = BuyAndHoldStrategy(_SYM)
    app = _build_app(strategy)
    # Handed backtest edges, the root produces a BacktestingEngine on a simulated
    # clock — no consumer branched on mode to make that happen.
    assert isinstance(app.driver, BacktestingEngine)
    assert isinstance(app.clock, SimulatedClock)
    # The exact strategy instance injected is the one the engine drives.
    assert app.driver.strategy is strategy


def test_foundation_only_application_has_no_driver() -> None:
    app = CompositionRoot(MappingConfigLoader(_BACKTEST_CONFIG)).build()
    assert app.driver is None


def test_partial_research_wiring_is_rejected() -> None:
    # A market-data provider but no broker (nor the rest) is a half-wired pipeline:
    # it must fail loud, not collapse silently to driver=None (doc 09 §4.2).
    with pytest.raises(ConfigurationError):
        CompositionRoot(
            MappingConfigLoader(_BACKTEST_CONFIG),
            market_data=_market_data(),
        ).build()


# --- 2. No-lookahead --------------------------------------------------------
class _RecordingStrategy:
    """Captures every observation it is handed, so the test can inspect them."""

    def __init__(self) -> None:
        self.seen: list[Observation] = []

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent:
        self.seen.append(observation)
        return Intent(target_weights={})


def test_strategy_never_observes_a_future_bar() -> None:
    strategy = _RecordingStrategy()
    _driver(_build_app(strategy)).run()

    assert len(strategy.seen) == len(_CALENDAR)
    for observation in strategy.seen:
        for bar in observation.bars.values():
            # A bar is only knowable at its close; nothing dated after the
            # decision instant may appear in the observation.
            assert bar.knowledge_time <= observation.as_of


def test_observation_at_first_close_excludes_later_sessions() -> None:
    strategy = _RecordingStrategy()
    _driver(_build_app(strategy)).run()

    first = strategy.seen[0]
    assert first.bars[_SYM].session == date(2024, 1, 1)


# --- 3. Decision / execution separation ------------------------------------
def test_order_decided_on_close_fills_at_next_open() -> None:
    result = _driver(_build_app(BuyAndHoldStrategy(_SYM))).run()

    # Buy-and-hold buys exactly once: the target (1000 shares) is decided at
    # session 1's close and filled at session 2's OPEN — never at the close price
    # the decision was based on. Constant closes mean no later rebalance.
    assert len(result.fills) == 1
    (fill,) = result.fills
    assert fill.quantity == 1000
    assert fill.price == Decimal(_OPENS[2])
    assert fill.fill_time == datetime(2024, 1, 2, 9, 15, tzinfo=UTC)
    assert fill.price != Decimal(_CLOSE)


# --- 4. Determinism ---------------------------------------------------------
def test_identical_inputs_produce_identical_results() -> None:
    first = _driver(_build_app(BuyAndHoldStrategy(_SYM))).run()
    second = _driver(_build_app(BuyAndHoldStrategy(_SYM))).run()
    assert first == second


# --- 5. Risk gate is unbypassable (doc 05 §5) ------------------------------
def test_a_rejecting_risk_engine_prevents_every_fill() -> None:
    # A rule that rejects the 1000-share * 200 target (value 200_000) by capping
    # per-position value far below it. No approved target ever reaches the broker,
    # so not one order is submitted and not one fill occurs.
    guarded = RiskEngine(rules=[MaxPositionValueRule(max_value=Decimal(1))])
    result = _driver(_build_app(BuyAndHoldStrategy(_SYM), risk=guarded)).run()

    assert result.fills == ()


def test_risk_rejection_is_recorded_as_control_flow() -> None:
    # Rejection is data, not an error: the refusal is captured in the result, with
    # a reason, rather than raising or vanishing silently (doc 05 §5.4, §7).
    guarded = RiskEngine(rules=[MaxPositionValueRule(max_value=Decimal(1))])
    result = _driver(_build_app(BuyAndHoldStrategy(_SYM), risk=guarded)).run()

    assert result.rejections
    first = result.rejections[0]
    assert not first.verdict.is_approved
    assert first.verdict.reasons


# --- 6. Unfilled orders are surfaced, not silently dropped -----------------
class _LateEntryStrategy:
    """Targets full weight only at the final decision instant, so the routed order
    has no next session open to fill against."""

    def __init__(self, symbol: Symbol, last: datetime) -> None:
        self._symbol = symbol
        self._last = last

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent:
        if as_of == self._last:
            return Intent(target_weights={self._symbol: Decimal(1)})
        return Intent(target_weights={})


def test_order_routed_at_the_final_close_is_surfaced_as_unfilled() -> None:
    strategy = _LateEntryStrategy(_SYM, _CALENDAR[-1])
    result = _driver(_build_app(strategy)).run()

    # The order is decided at the last close; there is no later open to fill it, so
    # it never fills — but it is recorded as unfilled rather than discarded.
    assert result.fills == ()
    assert len(result.unfilled_orders) == 1
    order = result.unfilled_orders[0]
    assert order.symbol == _SYM
    assert order.side is OrderSide.BUY
    assert order.quantity == 1000


# --- 7. Settlement invariant is enforced, not merely assumed ---------------
class _NeverFillingBroker:
    """A broker that accepts orders but never fills them — used to prove the engine
    asserts, rather than trusts, that fills settle between decisions."""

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


def test_unsettled_order_across_decisions_is_a_contract_violation() -> None:
    # If a broker leaves an order pending across two decision instants, ``positions``
    # would be stale and ``_route`` could emit a duplicate order. The engine refuses
    # to proceed rather than silently double a position.
    engine = BacktestingEngine(
        clock=SimulatedClock(_CALENDAR[0]),
        calendar=_CALENDAR,
        market_data=_market_data(),
        strategy=BuyAndHoldStrategy(_SYM),
        portfolio=PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor()),
        risk=RiskEngine(),
        broker=_NeverFillingBroker(),
        universe=[_SYM],
    )
    with pytest.raises(ContractViolation):
        engine.run()


# --- 8. Sector-aware rules are usable from the single-strategy engine -------
def _sector_engine(
    risk: RiskEngine, sectors: dict[Symbol, str] | None
) -> BacktestingEngine:
    data = _market_data()
    return BacktestingEngine(
        clock=SimulatedClock(_CALENDAR[0]),
        calendar=_CALENDAR,
        market_data=data,
        strategy=BuyAndHoldStrategy(_SYM),
        portfolio=PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor()),
        risk=risk,
        broker=SimulatedBroker(data),
        universe=[_SYM],
        sectors=sectors,
    )


def test_sector_rule_is_evaluable_when_sectors_are_wired() -> None:
    # A permissive cap (100%) that a single-name book sits exactly at: with the sector
    # map threaded through, the rule can attribute the position and approves, so the
    # buy-and-hold fill occurs. This is the path the single-strategy engine previously
    # lacked -- sectors could not reach the risk state at all.
    guarded = RiskEngine(rules=[SectorConcentrationRule(max_sector_weight=Decimal(1))])
    result = _sector_engine(guarded, {_SYM: "IT"}).run()
    assert len(result.fills) == 1
    assert result.rejections == ()


def test_sector_rule_fails_safe_when_no_sectors_are_wired() -> None:
    # Same rule, same book, but no sector map: the rule cannot attribute the position
    # and fails safe (doc 05 §5.4), so every target is rejected and nothing fills. This
    # is why threading ``sectors`` is required to *use* the rule, not merely to pass it.
    guarded = RiskEngine(rules=[SectorConcentrationRule(max_sector_weight=Decimal(1))])
    result = _sector_engine(guarded, None).run()
    assert result.fills == ()
    assert result.rejections


# --- 9. The run emits a marked-to-market equity curve ----------------------
def test_run_emits_one_equity_point_per_decision_instant() -> None:
    result = _driver(_build_app(BuyAndHoldStrategy(_SYM))).run()
    # Exactly one account-value point per session close, stamped at that close, in
    # calendar order -- the substrate Analytics and the ledger consume (doc 11 §4).
    assert [point.at for point in result.equity_points] == _CALENDAR
    # The first close precedes any fill (buy-and-hold's order fills at the next open),
    # so the book is flat and the account value is exactly the starting capital.
    assert result.equity_points[0].value == _CAPITAL


def test_equity_curve_marks_held_positions_at_observed_prices() -> None:
    result = _driver(_build_app(BuyAndHoldStrategy(_SYM))).run()
    curve = result.equity_points
    # Buy-and-hold buys 1000 shares at the Jan-2 open (102) and they mark at the 200
    # close: once the position is held the account value steps up by the unrealised
    # gain, net of charges. The curve reflects marks, not just cash movement.
    assert curve[0].value == _CAPITAL
    assert curve[1].value > curve[0].value
    assert curve[-1].value > _CAPITAL
