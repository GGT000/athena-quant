"""Logging (doc 09 §6): structured, leveled, correlated logging as a uniform
capability — observation only, never a data channel and never swallowing errors.

Concrete sink(s) and wire format are a deferred build-phase decision (doc 09 §12
item 2); the :class:`LogSink` port keeps that choice out of the logger.
"""

from __future__ import annotations

from algroww.foundation.logging.core import (
    CorrelationContext,
    Logger,
    LogLevel,
    LogRecord,
    LogSink,
    NullSink,
    RecordingSink,
    StructuredLogger,
)

__all__ = [
    "CorrelationContext",
    "LogLevel",
    "LogRecord",
    "LogSink",
    "Logger",
    "NullSink",
    "RecordingSink",
    "StructuredLogger",
]
