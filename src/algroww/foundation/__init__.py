"""algroww.foundation — the cross-cutting foundation (doc 09).

Mechanism, never policy; the innermost ring, depending on nothing above it. The
five subsystems of doc 09 §3 map to subpackages:

- ``core``       — Core Infrastructure: composition root, clock, event bus,
                   identifiers/value types, error taxonomy (§4).
- ``config``     — Configuration: typed, validated run parameters and secret
                   references (§5).
- ``logging``    — Logging: structured, leveled, correlated observation (§6).
- ``monitoring`` — System-Health Monitoring: operational health + signal-only
                   kill-switch (§7).
- ``database``   — Database Layer: versioned references and storage contracts
                   (§8).

The most common entry points are re-exported here for convenience.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from algroww.foundation.config import (
    AlgrowwConfig,
    ConfigLoader,
    MappingConfigLoader,
    RunMode,
    TomlConfigLoader,
)
from algroww.foundation.core import (
    AlgrowwError,
    Clock,
    SimulatedClock,
    SystemClock,
)
from algroww.foundation.database import VersionRef
from algroww.foundation.logging import Logger, LogLevel, StructuredLogger
from algroww.foundation.monitoring import HealthMonitor, HealthStatus

if TYPE_CHECKING:
    from algroww.foundation.composition import Application, CompositionRoot

__all__ = [
    "Application",
    "AlgrowwConfig",
    "AlgrowwError",
    "Clock",
    "CompositionRoot",
    "ConfigLoader",
    "HealthMonitor",
    "HealthStatus",
    "LogLevel",
    "Logger",
    "MappingConfigLoader",
    "RunMode",
    "SimulatedClock",
    "StructuredLogger",
    "SystemClock",
    "TomlConfigLoader",
    "VersionRef",
]


def __getattr__(name: str) -> object:
    # The composition root depends on *every* ring (it is where they are wired
    # together), so importing it eagerly here would create a cycle: an outer-ring
    # module importing ``algroww.foundation.core`` re-enters this package before
    # the root's own dependencies are initialised. It is therefore resolved
    # lazily — reachable as ``algroww.foundation.CompositionRoot`` but imported
    # only on first access, never during ring bootstrapping.
    if name in ("Application", "CompositionRoot"):
        from algroww.foundation import composition

        return getattr(composition, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

