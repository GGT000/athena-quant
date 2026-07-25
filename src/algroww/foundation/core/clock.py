"""The injectable clock abstraction (doc 09 §4.3).

Time is a *primitive, injected dependency* — never read ambiently. This is the
linchpin of both research determinism and correct live behaviour: the
Backtesting Engine injects a deterministic :class:`SimulatedClock`; the Live
Runtime injects a wall-clock :class:`SystemClock`. The identical core runs
against either, and cannot tell which it got — which is exactly the guarantee
that makes research trustworthy (doc 01 §10).

No production code anywhere else may call ``datetime.now()`` directly; it must
depend on a :class:`Clock`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Protocol, runtime_checkable

from algroww.foundation.core.errors import ClockError, ContractViolation


@runtime_checkable
class Clock(Protocol):
    """A source of the current time.

    Implementations must return timezone-aware datetimes. Consumers depend on
    this port, never on a concrete clock, so mode (backtest vs. live) is a wiring
    decision at the composition root, not a branch in the consumer.
    """

    def now(self) -> datetime: ...


class ClockSyncMonitor(Protocol):
    """Reports whether the live wall clock's time source is trustworthy.

    Injected into :class:`SystemClock` so the Live Runtime can assert
    synchronisation freshness before ticking (doc 09 §4.3). Implementations raise
    :class:`ClockError` when synchronisation is stale.
    """

    def assert_fresh(self) -> None: ...


def _require_aware(moment: datetime, argument: str) -> datetime:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ContractViolation(f"{argument} must be timezone-aware")
    return moment


class SimulatedClock:
    """A deterministic clock whose time only moves when explicitly advanced.

    Used in backtests: identical inputs yield identical timelines, so a run is
    perfectly reproducible (doc 03). Time is monotonic — attempting to move it
    backward is a :class:`ClockError`, because a backward jump would corrupt
    event ordering and reproducibility.
    """

    def __init__(self, start: datetime) -> None:
        self._now = _require_aware(start, "start")

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        if delta < timedelta(0):
            raise ClockError("simulated time cannot move backward")
        self._now = self._now + delta

    def advance_to(self, moment: datetime) -> None:
        target = _require_aware(moment, "moment")
        if target < self._now:
            raise ClockError("simulated time cannot move backward")
        self._now = target


class SystemClock:
    """The real wall clock, used for paper/live runs.

    Sourced from the system clock, which in live operation is assumed to be
    NTP-disciplined. When a :class:`ClockSyncMonitor` is injected, the Live
    Runtime calls :meth:`assert_synced` before ticking; a stale source is a
    fail-safe halt rather than a silent proceed (doc 09 §4.3).
    """

    def __init__(
        self,
        *,
        tz: timezone = UTC,
        sync_monitor: ClockSyncMonitor | None = None,
    ) -> None:
        self._tz = tz
        self._sync_monitor = sync_monitor

    def now(self) -> datetime:
        return datetime.now(self._tz)

    def assert_synced(self) -> None:
        if self._sync_monitor is not None:
            self._sync_monitor.assert_fresh()
