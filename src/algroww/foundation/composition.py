"""The composition root — where the whole system is wired (doc 09 §4.2).

This is the single place where concrete adapters are constructed and injected
into ports, and where run mode is chosen by *wiring*, not by branching. It is the
physical realisation of dependency injection (doc 01 §8, ADR-0003) and of
research/production parity (doc 01 §10): the identical core runs against a
simulated clock + simulated edges (backtest) or a wall clock + live edges
(paper/live), and no subsystem above ever learns which.

The startup sequence is fixed and validated (doc 09 §4.2). Steps 1-4 and 8 always
construct the foundation spine; steps 5-7 (edges, core, driver) construct the
research pipeline *when the pipeline edges are injected*, and remain inert
extension points otherwise (the Phase-0 foundation-only application). The driver
step realises mode by wiring: a simulated clock + simulated edges builds a
backtesting engine, a wall clock + live edges builds a Live Runtime, and no
subsystem above ever learns which. The sequence itself is written out in full so
the *order* — the thing every guarantee above depends on — is legible and testable
from the start.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from algroww.data.market_data import MarketDataPort
from algroww.domain.backtesting import BacktestingEngine, MultiStrategyBacktestingEngine
from algroww.domain.live import LiveRuntime, MultiStrategyLiveRuntime
from algroww.domain.portfolio import MultiStrategyPortfolioEngine, PortfolioEngine
from algroww.domain.risk import RiskEngine
from algroww.domain.strategy import Strategy
from algroww.execution.broker import Broker
from algroww.foundation.config.loader import ConfigLoader
from algroww.foundation.config.models import AlgrowwConfig, RunMode
from algroww.foundation.config.secrets import SecretResolver
from algroww.foundation.core.clock import (
    Clock,
    ClockSyncMonitor,
    SimulatedClock,
    SystemClock,
)
from algroww.foundation.core.errors import ConfigurationError
from algroww.foundation.core.events import EventBus, InProcessEventBus
from algroww.foundation.core.identifiers import StrategyId, Symbol
from algroww.foundation.core.numeric import install_decimal_context
from algroww.foundation.logging.core import (
    CorrelationContext,
    LogSink,
    NullSink,
    StructuredLogger,
)
from algroww.foundation.monitoring.core import (
    AlertChannel,
    HealthMonitor,
    KillSwitchSignal,
)

# A run has one strategy source (a single strategy or a mapping of them), one portfolio
# engine of the matching arity, and one driver of the matching arity. Which arity is a
# pure *wiring* decision, resolved here — never a branch a subsystem above takes.
_StrategySource = Strategy | Mapping[StrategyId, Strategy]
_PortfolioSource = PortfolioEngine | MultiStrategyPortfolioEngine
_Driver = (
    BacktestingEngine
    | MultiStrategyBacktestingEngine
    | LiveRuntime
    | MultiStrategyLiveRuntime
)


@dataclass(frozen=True, slots=True)
class Application:
    """The fully-constructed, ready-to-run object graph.

    Always holds the foundation spine (validated config, resolved mode, injected
    clock, event bus, logger, and health monitor). ``driver`` is the run's engine:
    a :class:`BacktestingEngine` / :class:`MultiStrategyBacktestingEngine` when a
    simulated clock and backtest edges are wired, a :class:`LiveRuntime` /
    :class:`MultiStrategyLiveRuntime` when a wall clock and live edges are wired, and
    ``None`` for a foundation-only application. Both backtest-vs-live *and* single-vs
    multi-strategy are wiring choices, not code branches: the same startup sequence
    produces whichever driver the edges supplied imply. It is always constructed
    here, never by the subsystems themselves.
    """

    config: AlgrowwConfig
    mode: RunMode
    clock: Clock
    event_bus: EventBus
    logger: StructuredLogger
    health_monitor: HealthMonitor
    driver: _Driver | None = None


class CompositionRoot:
    """Constructs an :class:`Application` via the validated startup sequence.

    Construction is *total and validated before the first tick* (doc 09 §4.2):
    :meth:`build` either returns a fully-wired application or raises — it never
    returns a half-constructed graph.
    """

    def __init__(
        self,
        loader: ConfigLoader,
        *,
        secret_resolver: SecretResolver | None = None,
        clock_sync_monitor: ClockSyncMonitor | None = None,
        event_bus: EventBus | None = None,
        log_sink: LogSink | None = None,
        kill_switch: KillSwitchSignal | None = None,
        alert_channel: AlertChannel | None = None,
        market_data: MarketDataPort | None = None,
        broker: Broker | None = None,
        strategy: Strategy | None = None,
        strategies: Mapping[StrategyId, Strategy] | None = None,
        portfolio: _PortfolioSource | None = None,
        risk: RiskEngine | None = None,
        universe: Sequence[Symbol] | None = None,
        calendar: Sequence[datetime] | None = None,
        sectors: Mapping[Symbol, str] | None = None,
    ) -> None:
        self._loader = loader
        self._secret_resolver = secret_resolver
        self._clock_sync_monitor = clock_sync_monitor
        self._event_bus = event_bus
        self._log_sink = log_sink
        self._kill_switch = kill_switch
        self._alert_channel = alert_channel
        self._market_data = market_data
        self._broker = broker
        self._strategy = strategy
        self._strategies = strategies
        self._portfolio = portfolio
        self._risk = risk
        self._universe = universe
        self._calendar = calendar
        self._sectors = sectors

    def build(self) -> Application:
        """Run the fixed startup sequence and return the wired application."""
        install_decimal_context()  # step 0 — pin Decimal precision before any math
        config = self._load_and_validate_config()  # step 1
        mode = config.run_mode  # step 2 — data-driven selection, not a branch
        self._validate_research_wiring(mode)  # fail loud on partial wiring, before construction
        self._resolve_secrets(config, mode)  # step 3
        clock = self._construct_clock(config, mode)  # step 4
        edges = self._construct_edges(config, mode)  # step 5 — Phase 1/4
        core = self._construct_core(config, edges)  # step 6 — Phase 1
        driver = self._construct_driver(config, mode, clock, edges, core)  # step 7
        event_bus, logger, health_monitor = self._wire_cross_cutting_services(clock)  # step 8
        return Application(
            config=config,
            mode=mode,
            clock=clock,
            event_bus=event_bus,
            logger=logger,
            health_monitor=health_monitor,
            driver=driver,
        )

    # --- Wiring coherence -------------------------------------------------
    def _validate_research_wiring(self, mode: RunMode) -> None:
        """Reject a half-wired research pipeline before anything constructs.

        The research pipeline (edges + core + driver inputs) is one coherent unit:
        a market-data provider and a broker, a *strategy source*, a Portfolio Engine
        and a Risk Engine, and the universe that bounds a run. Either *none* of these
        are injected (the foundation-only application) or *all* of them are. A partial
        set — say a market-data provider but no broker — would otherwise collapse
        silently to ``driver=None``, contradicting the composition-root ethos that
        construction is total and validated before the first tick (doc 09 §4.2).
        Missing pieces are named so the mistake is obvious.

        The strategy source is *exactly one* of a single ``strategy`` or a
        ``strategies`` mapping — single- vs multi-strategy is a wiring decision, and
        supplying both is a contradiction the root rejects rather than silently
        favouring one. ``sectors`` is optional reference data, not part of the group.

        ``calendar`` is a *backtest-only* driver input: a backtest replays a fixed
        span of historical decision instants, so it belongs in the group for backtest
        runs. Paper/live runs are tick-driven — an external scheduler supplies each
        wall-clock instant — so a calendar is not merely optional there but wrong, and
        wiring one is rejected loudly rather than silently ignored. This is why the
        coherence check is resolved *after* the mode is known (doc 01 §10 parity: the
        pipeline is identical across modes; only the time source differs).
        """
        if self._strategy is not None and self._strategies is not None:
            raise ConfigurationError(
                "supply exactly one strategy source: a single `strategy` or a "
                "`strategies` mapping, not both"
            )
        if mode is not RunMode.BACKTEST and self._calendar is not None:
            raise ConfigurationError(
                "a calendar is a backtest-only driver input; paper/live runs are "
                "tick-driven and must not wire a calendar"
            )
        strategy_source = self._strategy if self._strategy is not None else self._strategies
        group: dict[str, object | None] = {
            "market_data": self._market_data,
            "broker": self._broker,
            "strategy": strategy_source,
            "portfolio": self._portfolio,
            "risk": self._risk,
            "universe": self._universe,
        }
        if mode is RunMode.BACKTEST:
            group["calendar"] = self._calendar
        supplied = [name for name, value in group.items() if value is not None]
        if not supplied or len(supplied) == len(group):
            return
        missing = [name for name, value in group.items() if value is None]
        raise ConfigurationError(
            "partial research wiring: supplied "
            f"{sorted(supplied)} but missing {sorted(missing)}; "
            "wire the whole pipeline or none of it"
        )

    # --- Step 1 -----------------------------------------------------------
    def _load_and_validate_config(self) -> AlgrowwConfig:
        # AlgrowwConfig validates itself on construction; the loader raises on
        # malformed input. Either way, invalid configuration fails here, first.
        return self._loader.load()

    # --- Step 3 -----------------------------------------------------------
    def _resolve_secrets(self, config: AlgrowwConfig, mode: RunMode) -> None:
        # Backtests touch no live credentials. For paper/live, confirm every
        # referenced secret actually resolves *now*, before anything constructs,
        # so a missing credential is a fail-fast startup error (doc 09 §5.4).
        if mode is RunMode.BACKTEST:
            return
        if self._secret_resolver is None:
            # Config validation already proved the references are present; without
            # a resolver we cannot confirm their values, which is unacceptable for
            # a capital-affecting run.
            raise ConfigurationError(
                f"{mode.value} run requires a secret resolver to confirm credentials"
            )
        for ref in config.secret_refs.values():
            self._secret_resolver.resolve(ref)

    # --- Step 4 -----------------------------------------------------------
    def _construct_clock(self, config: AlgrowwConfig, mode: RunMode) -> Clock:
        if mode is RunMode.BACKTEST:
            # Guaranteed present by AlgrowwConfig validation, but assert for the
            # type checker and for a loud failure if that invariant ever changes.
            if config.simulation_start is None:
                raise ConfigurationError("backtest reached clock construction without a start")
            return SimulatedClock(config.simulation_start)
        return SystemClock(sync_monitor=self._clock_sync_monitor)

    # --- Step 5 (Phase 1/4) ----------------------------------------------
    def _construct_edges(
        self, config: AlgrowwConfig, mode: RunMode
    ) -> tuple[MarketDataPort, Broker] | None:
        """Construct the data-provider and broker adapters for the mode.

        Returns the injected edges behind their ports (docs 02/06), or ``None``
        when no edges were supplied — the foundation-only application. The edges
        are interchangeable adapters (doc 01 §7 rule 6): the core above never sees
        which pair it got.
        """
        if self._market_data is None or self._broker is None:
            return None
        return (self._market_data, self._broker)

    # --- Step 6 (Phase 1) -------------------------------------------------
    def _construct_core(
        self, config: AlgrowwConfig, edges: tuple[MarketDataPort, Broker] | None
    ) -> tuple[_StrategySource, _PortfolioSource, RiskEngine] | None:
        """Construct the mode-agnostic core, injecting the ports from step 5.

        In this slice the core is the injected strategy source (a single strategy or
        a mapping of them), the Portfolio Engine of the matching arity, and the
        independent Risk Engine (the Feature Engine lands in later Phase-1 work,
        doc 04). Returns ``None`` when there are no edges to drive. The core is
        identical across modes and never sees which adapters it got — and the Risk
        gate is wired in unconditionally, so no run can exist without it.
        """
        if edges is None:
            return None
        source = self._resolve_strategy_source()
        if source is None:
            raise ConfigurationError(
                "research core requires an injected strategy or strategies mapping"
            )
        if self._portfolio is None:
            raise ConfigurationError("research core requires an injected portfolio engine")
        if self._risk is None:
            raise ConfigurationError("research core requires an injected risk engine")
        return (source, self._portfolio, self._risk)

    def _resolve_strategy_source(self) -> _StrategySource | None:
        # Exactly-one-source is already enforced in _validate_research_wiring; here we
        # simply pick whichever was supplied. An empty strategies mapping is a wiring
        # error surfaced now rather than as a ContractViolation deep in the engine.
        if self._strategies is not None:
            if not self._strategies:
                raise ConfigurationError(
                    "strategies mapping is empty; supply at least one strategy"
                )
            return self._strategies
        return self._strategy

    # --- Step 7 (Phase 1/4) ----------------------------------------------
    def _construct_driver(
        self,
        config: AlgrowwConfig,
        mode: RunMode,
        clock: Clock,
        edges: tuple[MarketDataPort, Broker] | None,
        core: tuple[_StrategySource, _PortfolioSource, RiskEngine] | None,
    ) -> _Driver | None:
        """Construct the driver: the Backtesting Engine (simulated time) or the Live
        Runtime (wall-clock time), plus the Execution Engine wired to the broker port
        (docs 03/06).

        Mode is honoured by *wiring*, not branching. Given backtest edges and a
        backtest mode, this returns a :class:`BacktestingEngine` (single strategy) or
        a :class:`MultiStrategyBacktestingEngine` (a strategies mapping) bound to the
        injected :class:`SimulatedClock`; given live edges and a paper/live mode it
        returns a :class:`LiveRuntime` / :class:`MultiStrategyLiveRuntime` bound to the
        wall :class:`SystemClock`; and with no edges there is no driver. Both the
        backtest-vs-live *and* single-vs-multi choices are dispatched on wiring — the
        run mode and the *shape* of the injected source — never a code branch a
        subsystem above takes. The pipeline handed to either driver is identical; only
        the time source and the presence of a fixed replay calendar differ.
        """
        if edges is None or core is None:
            return None
        if self._universe is None:
            raise ConfigurationError("a research driver requires a universe")
        market_data, broker = edges
        source, portfolio, risk = core
        if mode is RunMode.BACKTEST:
            return self._construct_backtest_driver(
                clock, market_data, broker, source, portfolio, risk, self._universe
            )
        return self._construct_live_driver(
            clock, market_data, broker, source, portfolio, risk, self._universe
        )

    def _construct_backtest_driver(
        self,
        clock: Clock,
        market_data: MarketDataPort,
        broker: Broker,
        source: _StrategySource,
        portfolio: _PortfolioSource,
        risk: RiskEngine,
        universe: Sequence[Symbol],
    ) -> _Driver:
        # A backtest replays a fixed span of historical instants on simulated time.
        if self._calendar is None:
            raise ConfigurationError("backtest driver requires a calendar")
        if not isinstance(clock, SimulatedClock):
            raise ConfigurationError("backtest driver requires a simulated clock")
        if isinstance(source, Mapping):
            return MultiStrategyBacktestingEngine(
                clock=clock,
                calendar=self._calendar,
                market_data=market_data,
                strategies=source,
                portfolio=self._require_multi_portfolio(portfolio),
                risk=risk,
                broker=broker,
                universe=universe,
                sectors=self._sectors,
            )
        return BacktestingEngine(
            clock=clock,
            calendar=self._calendar,
            market_data=market_data,
            strategy=source,
            portfolio=self._require_single_portfolio(portfolio),
            risk=risk,
            broker=broker,
            universe=universe,
            sectors=self._sectors,
        )

    def _construct_live_driver(
        self,
        clock: Clock,
        market_data: MarketDataPort,
        broker: Broker,
        source: _StrategySource,
        portfolio: _PortfolioSource,
        risk: RiskEngine,
        universe: Sequence[Symbol],
    ) -> _Driver:
        # Paper/live are tick-driven: no historical calendar. An external scheduler
        # advances the wall clock; the SystemClock built in step 4 satisfies the
        # LiveClock port (now + assert_synced), so the runtime can fail safe on drift.
        if not isinstance(clock, SystemClock):
            raise ConfigurationError("live driver requires a system clock")
        if isinstance(source, Mapping):
            return MultiStrategyLiveRuntime(
                clock=clock,
                market_data=market_data,
                strategies=source,
                portfolio=self._require_multi_portfolio(portfolio),
                risk=risk,
                broker=broker,
                universe=universe,
                sectors=self._sectors,
                alert_channel=self._alert_channel,
            )
        return LiveRuntime(
            clock=clock,
            market_data=market_data,
            strategy=source,
            portfolio=self._require_single_portfolio(portfolio),
            risk=risk,
            broker=broker,
            universe=universe,
            sectors=self._sectors,
            alert_channel=self._alert_channel,
        )

    @staticmethod
    def _require_multi_portfolio(portfolio: _PortfolioSource) -> MultiStrategyPortfolioEngine:
        # Arity is a wiring decision: a strategies mapping must be paired with the
        # many-strategy portfolio engine, never silently coerced.
        if not isinstance(portfolio, MultiStrategyPortfolioEngine):
            raise ConfigurationError(
                "a strategies mapping requires a MultiStrategyPortfolioEngine"
            )
        return portfolio

    @staticmethod
    def _require_single_portfolio(portfolio: _PortfolioSource) -> PortfolioEngine:
        if not isinstance(portfolio, PortfolioEngine):
            raise ConfigurationError("a single strategy requires a PortfolioEngine")
        return portfolio

    # --- Step 8 -----------------------------------------------------------
    def _wire_cross_cutting_services(
        self, clock: Clock
    ) -> tuple[EventBus, StructuredLogger, HealthMonitor]:
        # The observation/coordination services shared by every subsystem: the
        # event bus, a structured logger stamping records with the injected clock,
        # and a system-health monitor holding the signal-only kill-switch and
        # alert ports. Correlation context is empty at foundation startup; the
        # driver enriches it per-run via ``logger.with_context`` (doc 09 §6.2).
        event_bus = self._event_bus if self._event_bus is not None else InProcessEventBus()
        sink = self._log_sink if self._log_sink is not None else NullSink()
        logger = StructuredLogger(sink, clock, CorrelationContext())
        health_monitor = HealthMonitor(
            kill_switch=self._kill_switch,
            alert_channel=self._alert_channel,
        )
        return event_bus, logger, health_monitor
