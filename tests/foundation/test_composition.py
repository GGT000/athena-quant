"""Composition-root tests (doc 09 §4.2): construction is total and validated
before use, and mode (backtest vs. live) is realised purely by wiring — the same
root, handed a different config, produces a different clock with no branching in
any consumer.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.domain.allocation import EqualAllocation
from algroww.domain.backtesting import BacktestingEngine, MultiStrategyBacktestingEngine
from algroww.domain.live import LiveRuntime, MultiStrategyLiveRuntime
from algroww.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioEngine,
    WeightedConstructor,
)
from algroww.domain.risk import RiskEngine
from algroww.domain.strategy import BuyAndHoldStrategy
from algroww.execution.broker import SimulatedBroker
from algroww.foundation.composition import Application, CompositionRoot
from algroww.foundation.config.loader import MappingConfigLoader
from algroww.foundation.config.models import BROKER_SECRET_REF, RunMode
from algroww.foundation.config.secrets import MappingSecretResolver
from algroww.foundation.core.clock import SimulatedClock, SystemClock
from algroww.foundation.core.errors import ConfigurationError
from algroww.foundation.core.events import InProcessEventBus
from algroww.foundation.core.identifiers import StrategyId, Symbol
from algroww.foundation.logging.core import LogLevel, RecordingSink, StructuredLogger
from algroww.foundation.monitoring.core import HealthMonitor

_BACKTEST = {
    "run_mode": "backtest",
    "environment": "dev",
    "random_seed": 1,
    "simulation_start": "2024-01-01T09:15:00+00:00",
}
_LIVE = {
    "run_mode": "live",
    "environment": "prod",
    "secret_refs": {BROKER_SECRET_REF: "UPSTOX_TOKEN"},
}
_PAPER = {
    "run_mode": "paper",
    "environment": "dev",
    "secret_refs": {BROKER_SECRET_REF: "UPSTOX_TOKEN"},
}


def test_backtest_wires_a_simulated_clock() -> None:
    app = CompositionRoot(MappingConfigLoader(_BACKTEST)).build()
    assert isinstance(app, Application)
    assert app.mode is RunMode.BACKTEST
    assert isinstance(app.clock, SimulatedClock)
    assert app.clock.now() == datetime(2024, 1, 1, 9, 15, tzinfo=UTC)
    assert isinstance(app.event_bus, InProcessEventBus)


def test_cross_cutting_services_are_wired() -> None:
    app = CompositionRoot(MappingConfigLoader(_BACKTEST)).build()
    assert isinstance(app.logger, StructuredLogger)
    assert isinstance(app.health_monitor, HealthMonitor)


def test_wired_logger_uses_the_injected_clock() -> None:
    sink = RecordingSink()
    app = CompositionRoot(MappingConfigLoader(_BACKTEST), log_sink=sink).build()
    app.logger.info("startup")
    assert len(sink.records) == 1
    # The logger stamps records with the same simulated clock the app runs on.
    assert sink.records[0].timestamp == app.clock.now()
    assert sink.records[0].level is LogLevel.INFO


def test_live_wires_a_system_clock_when_secrets_resolve() -> None:
    root = CompositionRoot(
        MappingConfigLoader(_LIVE),
        secret_resolver=MappingSecretResolver({"UPSTOX_TOKEN": "abc"}),
    )
    app = root.build()
    assert app.mode is RunMode.LIVE
    assert isinstance(app.clock, SystemClock)


def test_mode_is_purely_a_wiring_decision() -> None:
    # Same construction path, different config -> different injected clock. No
    # consumer branches on mode; only the wiring differs.
    backtest = CompositionRoot(MappingConfigLoader(_BACKTEST)).build()
    live = CompositionRoot(
        MappingConfigLoader(_LIVE),
        secret_resolver=MappingSecretResolver({"UPSTOX_TOKEN": "abc"}),
    ).build()
    assert type(backtest.clock) is not type(live.clock)


def test_live_without_resolver_fails_fast() -> None:
    with pytest.raises(ConfigurationError):
        CompositionRoot(MappingConfigLoader(_LIVE)).build()


def test_live_with_unresolvable_secret_fails_fast() -> None:
    root = CompositionRoot(
        MappingConfigLoader(_LIVE),
        secret_resolver=MappingSecretResolver({}),  # cannot resolve UPSTOX_TOKEN
    )
    with pytest.raises(ConfigurationError):
        root.build()


def test_invalid_config_fails_before_any_construction() -> None:
    with pytest.raises(ConfigurationError):
        CompositionRoot(MappingConfigLoader({"run_mode": "turbo"})).build()


# --- Research wiring: single- vs multi-strategy is a wiring decision --------
_SYM = Symbol("INFY")
_SID = StrategyId("s1")
_CAPITAL = Decimal(200_000)
_CALENDAR = [datetime(2024, 1, day, 15, 30, tzinfo=UTC) for day in (1, 2, 3)]


def _bar(day: int) -> Bar:
    return Bar(
        symbol=_SYM,
        session=date(2024, 1, day),
        open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
        close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
        open=Decimal("100"),
        high=Decimal("999"),
        low=Decimal("1"),
        close=Decimal("200"),
        volume=1000,
    )


def _market_data() -> InMemoryMarketData:
    return InMemoryMarketData([_bar(1), _bar(2), _bar(3)])


def _single_portfolio() -> PortfolioEngine:
    return PortfolioEngine(capital=_CAPITAL, constructor=WeightedConstructor())


def _multi_portfolio() -> MultiStrategyPortfolioEngine:
    return MultiStrategyPortfolioEngine(
        capital=_CAPITAL, allocation=EqualAllocation(), constructor=WeightedConstructor()
    )


def test_single_strategy_wiring_builds_the_single_strategy_driver() -> None:
    data = _market_data()
    app = CompositionRoot(
        MappingConfigLoader(_BACKTEST),
        market_data=data,
        broker=SimulatedBroker(data),
        strategy=BuyAndHoldStrategy(_SYM),
        portfolio=_single_portfolio(),
        risk=RiskEngine(),
        universe=[_SYM],
        calendar=_CALENDAR,
    ).build()
    assert isinstance(app.driver, BacktestingEngine)


def test_multi_strategy_is_purely_a_wiring_decision() -> None:
    # Swapping `strategy` for a `strategies` mapping (and the single portfolio engine
    # for its multi-strategy peer) is the *only* change: the same root, same startup
    # sequence, no mode flag or code branch anywhere above produces the many-strategy
    # driver. The arity is chosen by wiring, exactly as backtest-vs-live mode is.
    data = _market_data()
    strategies = {_SID: BuyAndHoldStrategy(_SYM)}
    app = CompositionRoot(
        MappingConfigLoader(_BACKTEST),
        market_data=data,
        broker=SimulatedBroker(data),
        strategies=strategies,
        portfolio=_multi_portfolio(),
        risk=RiskEngine(),
        universe=[_SYM],
        calendar=_CALENDAR,
    ).build()
    assert isinstance(app.driver, MultiStrategyBacktestingEngine)
    # The exact mapping injected is the one the engine drives.
    assert app.driver.strategies == dict(strategies)


def test_supplying_both_strategy_sources_fails_fast() -> None:
    # A single strategy and a strategies mapping are contradictory sources; the root
    # refuses rather than silently favouring one.
    data = _market_data()
    with pytest.raises(ConfigurationError):
        CompositionRoot(
            MappingConfigLoader(_BACKTEST),
            market_data=data,
            broker=SimulatedBroker(data),
            strategy=BuyAndHoldStrategy(_SYM),
            strategies={_SID: BuyAndHoldStrategy(_SYM)},
            portfolio=_single_portfolio(),
            risk=RiskEngine(),
            universe=[_SYM],
            calendar=_CALENDAR,
        ).build()


def test_mismatched_portfolio_arity_fails_fast() -> None:
    # A single strategy paired with a multi-strategy portfolio engine (or vice versa)
    # is an incoherent wiring the driver step rejects, not a silent coercion.
    data = _market_data()
    with pytest.raises(ConfigurationError):
        CompositionRoot(
            MappingConfigLoader(_BACKTEST),
            market_data=data,
            broker=SimulatedBroker(data),
            strategy=BuyAndHoldStrategy(_SYM),
            portfolio=_multi_portfolio(),
            risk=RiskEngine(),
            universe=[_SYM],
            calendar=_CALENDAR,
        ).build()


def test_strategies_mapping_counts_as_a_strategy_source_in_partial_wiring() -> None:
    # A strategies mapping with the broker omitted is partial wiring, and is named as
    # such — the mapping satisfies the strategy-source slot just as a single strategy
    # would, so the missing piece reported is the broker, not the strategy.
    data = _market_data()
    with pytest.raises(ConfigurationError, match="broker"):
        CompositionRoot(
            MappingConfigLoader(_BACKTEST),
            market_data=data,
            strategies={_SID: BuyAndHoldStrategy(_SYM)},
            portfolio=_multi_portfolio(),
            risk=RiskEngine(),
            universe=[_SYM],
            calendar=_CALENDAR,
        ).build()


# --- Live wiring: backtest vs. paper/live is a wiring decision --------------
def _resolver() -> MappingSecretResolver:
    return MappingSecretResolver({"UPSTOX_TOKEN": "abc"})


def _build_single(
    config: Mapping[str, object],
    *,
    secret_resolver: MappingSecretResolver | None = None,
    calendar: list[datetime] | None = None,
) -> Application:
    # Build a fresh single-strategy research pipeline (stateful edges rebuilt each
    # call) under the given config — the only thing that varies across modes.
    data = _market_data()
    return CompositionRoot(
        MappingConfigLoader(config),
        secret_resolver=secret_resolver,
        market_data=data,
        broker=SimulatedBroker(data),
        strategy=BuyAndHoldStrategy(_SYM),
        portfolio=_single_portfolio(),
        risk=RiskEngine(),
        universe=[_SYM],
        calendar=calendar,
    ).build()


def test_live_wiring_builds_the_single_strategy_live_runtime() -> None:
    app = _build_single(_LIVE, secret_resolver=_resolver())
    assert isinstance(app.driver, LiveRuntime)
    assert isinstance(app.clock, SystemClock)


def test_multi_strategy_live_wiring_builds_the_multi_live_runtime() -> None:
    data = _market_data()
    strategies = {_SID: BuyAndHoldStrategy(_SYM)}
    app = CompositionRoot(
        MappingConfigLoader(_LIVE),
        secret_resolver=_resolver(),
        market_data=data,
        broker=SimulatedBroker(data),
        strategies=strategies,
        portfolio=_multi_portfolio(),
        risk=RiskEngine(),
        universe=[_SYM],
    ).build()
    assert isinstance(app.driver, MultiStrategyLiveRuntime)
    assert app.driver.strategies == dict(strategies)


def test_paper_wiring_builds_a_live_runtime() -> None:
    # Paper is a distinct mode but the same tick-driven wall-clock driver as live —
    # it fills against live data under a live clock, committing no real capital.
    app = _build_single(_PAPER, secret_resolver=_resolver())
    assert app.mode is RunMode.PAPER
    assert isinstance(app.driver, LiveRuntime)
    assert isinstance(app.clock, SystemClock)


def test_live_is_purely_a_wiring_decision() -> None:
    # The identical research pipeline, handed a live config (and no replay calendar)
    # instead of a backtest config, produces the wall-clock Live Runtime in place of
    # the simulated Backtesting Engine. Nothing in the pipeline branches on mode; only
    # the injected clock and the presence of a calendar differ.
    backtest = _build_single(_BACKTEST, calendar=_CALENDAR)
    live = _build_single(_LIVE, secret_resolver=_resolver())
    assert isinstance(backtest.driver, BacktestingEngine)
    assert isinstance(live.driver, LiveRuntime)
    assert type(backtest.clock) is not type(live.clock)


def test_calendar_in_a_live_run_fails_fast() -> None:
    # A calendar is a backtest-only input: paper/live are tick-driven, so wiring a
    # replay calendar is a contradiction the root rejects rather than silently drops.
    with pytest.raises(ConfigurationError, match="calendar"):
        _build_single(_LIVE, secret_resolver=_resolver(), calendar=_CALENDAR)


