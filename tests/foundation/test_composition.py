"""Composition-root tests (doc 09 §4.2): construction is total and validated
before use, and mode (backtest vs. live) is realised purely by wiring — the same
root, handed a different config, produces a different clock with no branching in
any consumer.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from athena.foundation.composition import Application, CompositionRoot
from athena.foundation.config.loader import MappingConfigLoader
from athena.foundation.config.models import BROKER_SECRET_REF, RunMode
from athena.foundation.config.secrets import MappingSecretResolver
from athena.foundation.core.clock import SimulatedClock, SystemClock
from athena.foundation.core.errors import ConfigurationError
from athena.foundation.core.events import InProcessEventBus
from athena.foundation.logging.core import LogLevel, RecordingSink, StructuredLogger
from athena.foundation.monitoring.core import HealthMonitor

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
