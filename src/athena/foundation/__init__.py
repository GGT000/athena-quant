"""athena.foundation — the cross-cutting foundation (doc 09).

Mechanism, never policy; the innermost ring, depending on nothing above it. The
five subsystems of doc 09 §3 map to subpackages:

- ``core``       — Core Infrastructure: composition root, clock, event bus,
                   identifiers/value types, error taxonomy (§4).
- ``config``     — Configuration: typed, validated run parameters and secret
                   references (§5).
- ``logging``    — Logging (§6). *Layout only in Phase 0.*
- ``monitoring`` — System-Health Monitoring (§7). *Layout only in Phase 0.*
- ``database``   — Database Layer / storage contracts (§8). *Layout only in
                   Phase 0.*

The most common entry points are re-exported here for convenience.
"""

from __future__ import annotations

from athena.foundation.composition import Application, CompositionRoot
from athena.foundation.config import (
    AthenaConfig,
    ConfigLoader,
    MappingConfigLoader,
    RunMode,
)
from athena.foundation.core import (
    AthenaError,
    Clock,
    SimulatedClock,
    SystemClock,
)

__all__ = [
    "Application",
    "AthenaConfig",
    "AthenaError",
    "Clock",
    "CompositionRoot",
    "ConfigLoader",
    "MappingConfigLoader",
    "RunMode",
    "SimulatedClock",
    "SystemClock",
]

