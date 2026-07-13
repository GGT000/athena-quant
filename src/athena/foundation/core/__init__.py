"""Core Infrastructure primitives (doc 09 §4): injectable clock, event bus,
shared identifiers/value types, and the typed error taxonomy.

These are the innermost primitives on which the entire platform is assembled.
They are pure mechanism — no research or trading policy lives here, and nothing
here depends on ``config`` or any outer ring. The composition *root* that wires
these together (doc 09 §4.2) is the assembler for the whole foundation and
therefore lives one level up, at :mod:`athena.foundation.composition`, so this
primitives package stays dependency-free.
"""

from __future__ import annotations

from athena.foundation.core.clock import (
    Clock,
    ClockSyncMonitor,
    SimulatedClock,
    SystemClock,
)
from athena.foundation.core.errors import (
    AthenaError,
    BrokerError,
    ClockError,
    ConfigurationError,
    ContractViolation,
    DataError,
    StorageIntegrityError,
)
from athena.foundation.core.events import EventBus, InProcessEventBus
from athena.foundation.core.identifiers import (
    ExperimentId,
    HypothesisId,
    RunId,
    StrategyId,
    Symbol,
)

__all__ = [
    "AthenaError",
    "BrokerError",
    "Clock",
    "ClockError",
    "ClockSyncMonitor",
    "ConfigurationError",
    "ContractViolation",
    "DataError",
    "EventBus",
    "ExperimentId",
    "HypothesisId",
    "InProcessEventBus",
    "RunId",
    "SimulatedClock",
    "StorageIntegrityError",
    "StrategyId",
    "Symbol",
    "SystemClock",
]
