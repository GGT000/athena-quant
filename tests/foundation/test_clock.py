"""Clock tests (doc 09 §4.3): determinism, monotonicity, timezone-awareness, and
the live sync-freshness assertion.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from algroww.foundation.core.clock import SimulatedClock, SystemClock
from algroww.foundation.core.errors import ClockError, ContractViolation

_START = datetime(2024, 1, 1, 9, 15, tzinfo=UTC)


def test_simulated_clock_is_stable_until_advanced() -> None:
    clock = SimulatedClock(_START)
    assert clock.now() == _START
    assert clock.now() == _START  # reading does not move time


def test_simulated_clock_advances_deterministically() -> None:
    clock = SimulatedClock(_START)
    clock.advance(timedelta(minutes=5))
    assert clock.now() == _START + timedelta(minutes=5)


def test_two_simulated_clocks_with_same_inputs_agree() -> None:
    a, b = SimulatedClock(_START), SimulatedClock(_START)
    for _ in range(3):
        a.advance(timedelta(hours=1))
        b.advance(timedelta(hours=1))
    assert a.now() == b.now()


def test_simulated_clock_rejects_backward_advance() -> None:
    clock = SimulatedClock(_START)
    with pytest.raises(ClockError):
        clock.advance(timedelta(seconds=-1))


def test_simulated_clock_rejects_backward_jump() -> None:
    clock = SimulatedClock(_START)
    with pytest.raises(ClockError):
        clock.advance_to(_START - timedelta(seconds=1))


def test_simulated_clock_rejects_naive_start() -> None:
    with pytest.raises(ContractViolation):
        SimulatedClock(datetime(2024, 1, 1, 9, 15))  # noqa: DTZ001 — intentional


def test_system_clock_returns_timezone_aware_time() -> None:
    assert SystemClock().now().tzinfo is not None


def test_system_clock_asserts_sync_when_monitor_present() -> None:
    calls: list[int] = []

    class _Monitor:
        def assert_fresh(self) -> None:
            calls.append(1)

    SystemClock(sync_monitor=_Monitor()).assert_synced()
    assert calls == [1]


def test_system_clock_sync_failure_propagates() -> None:
    class _StaleMonitor:
        def assert_fresh(self) -> None:
            raise ClockError("stale")

    with pytest.raises(ClockError):
        SystemClock(sync_monitor=_StaleMonitor()).assert_synced()


def test_system_clock_without_monitor_is_a_noop() -> None:
    SystemClock().assert_synced()  # must not raise
