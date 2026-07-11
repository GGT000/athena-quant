"""The composition root — where the whole system is wired (doc 09 §4.2).

This is the single place where concrete adapters are constructed and injected
into ports, and where run mode is chosen by *wiring*, not by branching. It is the
physical realisation of dependency injection (doc 01 §8, ADR-0003) and of
research/production parity (doc 01 §10): the identical core runs against a
simulated clock + simulated edges (backtest) or a wall clock + live edges
(paper/live), and no subsystem above ever learns which.

The startup sequence is fixed and validated (doc 09 §4.2). In Phase 0 only the
foundation-level steps (1-4, 8) construct real objects; the edge/core/driver
steps (5-7) are explicit, named extension points that later phases fill in. The
sequence itself is written out now so the *order* — the thing every guarantee
above depends on — is legible and testable from the start.
"""

from __future__ import annotations

from dataclasses import dataclass

from athena.foundation.config.loader import ConfigLoader
from athena.foundation.config.models import AthenaConfig, RunMode
from athena.foundation.config.secrets import SecretResolver
from athena.foundation.core.clock import (
    Clock,
    ClockSyncMonitor,
    SimulatedClock,
    SystemClock,
)
from athena.foundation.core.errors import ConfigurationError
from athena.foundation.core.events import EventBus, InProcessEventBus
from athena.foundation.logging.core import (
    CorrelationContext,
    LogSink,
    NullSink,
    StructuredLogger,
)
from athena.foundation.monitoring.core import (
    AlertChannel,
    HealthMonitor,
    KillSwitchSignal,
)


@dataclass(frozen=True, slots=True)
class Application:
    """The fully-constructed, ready-to-run object graph.

    In Phase 0 this holds the foundation spine (validated config, resolved mode,
    injected clock, event bus, logger, and health monitor). Later phases extend
    it with the edge adapters, the core pipeline, and the driver — always
    constructed here, never by the subsystems themselves.
    """

    config: AthenaConfig
    mode: RunMode
    clock: Clock
    event_bus: EventBus
    logger: StructuredLogger
    health_monitor: HealthMonitor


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
    ) -> None:
        self._loader = loader
        self._secret_resolver = secret_resolver
        self._clock_sync_monitor = clock_sync_monitor
        self._event_bus = event_bus
        self._log_sink = log_sink
        self._kill_switch = kill_switch
        self._alert_channel = alert_channel

    def build(self) -> Application:
        """Run the fixed startup sequence and return the wired application."""
        config = self._load_and_validate_config()  # step 1
        mode = config.run_mode  # step 2 — data-driven selection, not a branch
        self._resolve_secrets(config, mode)  # step 3
        clock = self._construct_clock(config, mode)  # step 4
        self._construct_edges(config, mode)  # step 5 — Phase 1/4
        self._construct_core(config)  # step 6 — Phase 1
        self._construct_driver(config, mode)  # step 7 — Phase 1/4
        event_bus, logger, health_monitor = self._wire_cross_cutting_services(clock)  # step 8
        return Application(
            config=config,
            mode=mode,
            clock=clock,
            event_bus=event_bus,
            logger=logger,
            health_monitor=health_monitor,
        )

    # --- Step 1 -----------------------------------------------------------
    def _load_and_validate_config(self) -> AthenaConfig:
        # AthenaConfig validates itself on construction; the loader raises on
        # malformed input. Either way, invalid configuration fails here, first.
        return self._loader.load()

    # --- Step 3 -----------------------------------------------------------
    def _resolve_secrets(self, config: AthenaConfig, mode: RunMode) -> None:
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
    def _construct_clock(self, config: AthenaConfig, mode: RunMode) -> Clock:
        if mode is RunMode.BACKTEST:
            # Guaranteed present by AthenaConfig validation, but assert for the
            # type checker and for a loud failure if that invariant ever changes.
            if config.simulation_start is None:
                raise ConfigurationError("backtest reached clock construction without a start")
            return SimulatedClock(config.simulation_start)
        return SystemClock(sync_monitor=self._clock_sync_monitor)

    # --- Step 5 (Phase 1/4) ----------------------------------------------
    def _construct_edges(self, config: AthenaConfig, mode: RunMode) -> None:
        """Construct the data-provider and broker adapters for the mode.

        Extension point: the simulated/historical data provider and simulated
        broker (backtest) or live data provider and real broker (paper/live) are
        wired here, behind their ports (docs 02/06). Not yet implemented in
        Phase 0.
        """

    # --- Step 6 (Phase 1) -------------------------------------------------
    def _construct_core(self, config: AthenaConfig) -> None:
        """Construct the mode-agnostic core: Feature -> Strategy -> Portfolio ->
        Risk, injecting the ports from step 5 (docs 03-05).

        Extension point: not yet implemented in Phase 0. The core is identical
        across modes and never sees which adapters it got.
        """

    # --- Step 7 (Phase 1/4) ----------------------------------------------
    def _construct_driver(self, config: AthenaConfig, mode: RunMode) -> None:
        """Construct the driver: the Backtesting Engine (simulated time) or the
        Live Runtime (wall-clock time), plus the Execution Engine wired to the
        broker port (docs 03/06).

        Extension point: not yet implemented in Phase 0.
        """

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
