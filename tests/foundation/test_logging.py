"""Logging tests (doc 09 §6): structured records, injected-clock timestamps,
correlation context, and the observation-only boundary.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from algroww.foundation.core.clock import SimulatedClock
from algroww.foundation.core.identifiers import RunId
from algroww.foundation.logging.core import (
    CorrelationContext,
    LogLevel,
    RecordingSink,
    StructuredLogger,
)

_START = datetime(2024, 1, 1, tzinfo=UTC)


def _logger() -> tuple[StructuredLogger, RecordingSink, SimulatedClock]:
    sink = RecordingSink()
    clock = SimulatedClock(_START)
    return StructuredLogger(sink, clock), sink, clock


def test_log_emits_structured_record_with_fields() -> None:
    logger, sink, _ = _logger()
    logger.info("bar_received", symbol="INFY", bars=1)
    assert len(sink.records) == 1
    record = sink.records[0]
    assert record.level is LogLevel.INFO
    assert record.event == "bar_received"
    assert record.fields == {"symbol": "INFY", "bars": 1}


def test_timestamp_comes_from_injected_clock() -> None:
    logger, sink, clock = _logger()
    logger.info("first")
    clock.advance(timedelta(minutes=1))
    logger.info("second")
    assert sink.records[0].timestamp == _START
    assert sink.records[1].timestamp == _START + timedelta(minutes=1)


def test_levels_map_to_helpers() -> None:
    logger, sink, _ = _logger()
    logger.debug("d")
    logger.warning("w")
    logger.error("e")
    assert [r.level for r in sink.records] == [
        LogLevel.DEBUG,
        LogLevel.WARNING,
        LogLevel.ERROR,
    ]


def test_with_context_returns_new_logger_and_stamps_correlation() -> None:
    logger, sink, _ = _logger()
    ctx = CorrelationContext(run_id=RunId("run-1"))
    enriched = logger.with_context(ctx)
    assert enriched is not logger
    enriched.info("started")
    logger.info("no-context")
    assert sink.records[0].context.run_id == RunId("run-1")
    assert sink.records[1].context.run_id is None


def test_record_fields_are_immutable() -> None:
    logger, sink, _ = _logger()
    logger.info("event", key="value")
    record = sink.records[0]
    with pytest.raises(TypeError):
        record.fields["key"] = "mutated"  # type: ignore[index]
