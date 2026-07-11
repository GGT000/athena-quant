"""athena.foundation — the cross-cutting foundation (doc 09).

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

from athena.foundation.composition import Application, CompositionRoot
from athena.foundation.config import (
    AthenaConfig,
    ConfigLoader,
    MappingConfigLoader,
    RunMode,
    TomlConfigLoader,
)
from athena.foundation.core import (
    AthenaError,
    Clock,
    SimulatedClock,
    SystemClock,
)
from athena.foundation.database import VersionRef
from athena.foundation.logging import Logger, LogLevel, StructuredLogger
from athena.foundation.monitoring import HealthMonitor, HealthStatus

__all__ = [
    "Application",
    "AthenaConfig",
    "AthenaError",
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

