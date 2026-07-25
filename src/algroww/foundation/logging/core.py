"""Structured, leveled, correlated logging (doc 09 §6).

Logging is a uniform *observation* capability: structured records carrying
correlation context (run/experiment/strategy ids) so a run's entire behaviour can
be reconstructed and tied to its ledger entry (doc 07). It is bound by three hard
rules (doc 09 §6.3):

- **Observation, not communication.** Subsystems never pass data to each other
  via logs; logging has no influence on control flow. Logs are a *sink*, never a
  *channel*.
- **Never swallows errors.** Logging records an error; the error still propagates
  (doc 01 §11).
- **Structured and correlated.** Records are structured (an event name plus typed
  fields), not free-form strings, and carry the injected correlation context.

The concrete sink and wire format are a deferred build-phase decision (doc 09 §12
item 2); the :class:`LogSink` port keeps that choice out of the logger.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum
from types import MappingProxyType
from typing import Protocol

from algroww.foundation.core.clock import Clock
from algroww.foundation.core.identifiers import ExperimentId, RunId, StrategyId


class LogLevel(IntEnum):
    """Severity levels, ordered so a sink can filter by threshold."""

    DEBUG = 10
    INFO = 20
    WARNING = 30
    ERROR = 40


@dataclass(frozen=True, slots=True)
class CorrelationContext:
    """The identifiers that tie a log record back to its run and experiment.

    All fields are optional so the same context type serves foundation code that
    runs before a run id exists and domain code that has the full lineage.
    """

    run_id: RunId | None = None
    experiment_id: ExperimentId | None = None
    strategy_id: StrategyId | None = None


@dataclass(frozen=True, slots=True)
class LogRecord:
    """One structured log record. Immutable, self-describing."""

    timestamp: datetime
    level: LogLevel
    event: str
    fields: Mapping[str, object] = field(default_factory=dict)
    context: CorrelationContext = field(default_factory=CorrelationContext)

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))


class LogSink(Protocol):
    """Where structured records go. The format/destination lives behind here."""

    def emit(self, record: LogRecord) -> None: ...


class Logger(Protocol):
    """The logging capability injected into subsystems."""

    def log(self, level: LogLevel, event: str, **fields: object) -> None: ...

    def debug(self, event: str, **fields: object) -> None: ...

    def info(self, event: str, **fields: object) -> None: ...

    def warning(self, event: str, **fields: object) -> None: ...

    def error(self, event: str, **fields: object) -> None: ...


class NullSink:
    """Discards every record. The default when no sink is wired."""

    def emit(self, record: LogRecord) -> None:
        return None


class RecordingSink:
    """Keeps emitted records in memory, for tests and assertions."""

    def __init__(self) -> None:
        self.records: list[LogRecord] = []

    def emit(self, record: LogRecord) -> None:
        self.records.append(record)


class StructuredLogger:
    """A :class:`Logger` that stamps records with the injected clock's time and
    the injected correlation context, then hands them to a :class:`LogSink`.

    Time comes from the injected :class:`Clock`, never ``datetime.now()``, so
    logs are deterministic under a simulated clock in backtests (doc 09 §4.3).
    A logger never inspects a record to make a decision — it only observes.
    """

    def __init__(
        self,
        sink: LogSink,
        clock: Clock,
        context: CorrelationContext | None = None,
    ) -> None:
        self._sink = sink
        self._clock = clock
        self._context = context if context is not None else CorrelationContext()

    def with_context(self, context: CorrelationContext) -> StructuredLogger:
        """Return a new logger sharing the sink/clock but a richer context.

        Correlation context is added by returning a *new* logger rather than
        mutating this one, so a logger is safe to share and cannot be altered
        out from under another holder.
        """
        return StructuredLogger(self._sink, self._clock, context)

    def log(self, level: LogLevel, event: str, **fields: object) -> None:
        self._sink.emit(
            LogRecord(
                timestamp=self._clock.now(),
                level=level,
                event=event,
                fields=fields,
                context=self._context,
            )
        )

    def debug(self, event: str, **fields: object) -> None:
        self.log(LogLevel.DEBUG, event, **fields)

    def info(self, event: str, **fields: object) -> None:
        self.log(LogLevel.INFO, event, **fields)

    def warning(self, event: str, **fields: object) -> None:
        self.log(LogLevel.WARNING, event, **fields)

    def error(self, event: str, **fields: object) -> None:
        self.log(LogLevel.ERROR, event, **fields)
