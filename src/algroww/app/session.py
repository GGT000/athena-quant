"""The session run loop — the wall-clock cadence that lives *above* the tick (doc 01 §4.13).

The Live Runtime (``algroww.domain.live``) deliberately exposes a single ``tick()`` step,
not a loop: it decides and routes exactly one rebalance when asked, and asks its clock to
prove freshness first. It does *not* decide *when* to be asked, how long to run, or what to
do when a step fails. Doc 01 §4.13 is explicit that scheduling is a wiring concern above the
runtime, so it belongs here in the application ring, never inside the protected core.

:class:`SessionRunner` supplies that missing cadence and nothing more. It runs pre-flight
once, then repeatedly asks a :class:`SessionSchedule` for the next instant to act, waits for
it through an injected :class:`Sleeper`, drives one ``tick()``, and observes the outcome. It
owns three fail-safe stances, all matching the execution posture fixed in ADR-0005 ("no blind
retry — halt and alert"):

- **A raised error halts the session.** Pre-flight or a tick raising an :class:`AlgrowwError`
  (a stale clock, a broker failure, a data failure) stops the loop immediately, alerts, and
  reports the halt. The runner never swallows an error to keep trading, and never retries.
- **A halted tick halts the session.** A :class:`~algroww.domain.live.TickReport` can report a
  fail-safe halt without raising (a tripped kill-switch or a broker failure surfaced by the
  Execution Engine). The runner treats that exactly like a raised halt: stop and alert.
- **A rejection is normal.** A tick where the Risk gate declined the target is ordinary
  control flow, not a halt; the runner logs it and continues to the next scheduled instant.

Time is injected twice over — the schedule computes instants from a :class:`Clock`, and the
:class:`Sleeper` waits against one — so the entire loop is deterministic under a fake clock
with no wall-clock sleeping, exactly as the backtest and Live Runtime suites already are.
"""

from __future__ import annotations

import time as _time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Protocol, runtime_checkable

from algroww.domain.live import TickReport
from algroww.foundation.core.clock import Clock
from algroww.foundation.core.errors import AlgrowwError
from algroww.foundation.logging.core import Logger
from algroww.foundation.monitoring.core import AlertChannel

# NSE trades in India Standard Time (UTC+5:30), which observes no daylight saving, so a
# fixed offset is exact year-round (doc 06 §5.2). Reconstructed here rather than imported
# to keep the app ring free of a data-ring dependency for a single constant.
_IST = timezone(timedelta(hours=5, minutes=30))
_NSE_CLOSE = time(15, 30)
_SATURDAY = 5


@runtime_checkable
class LiveSession(Protocol):
    """The minimal shape the runner drives (doc 01 §4.13).

    Deliberately narrower than the concrete runtimes: the runner needs only to prove the
    session is ready once (``preflight``) and to advance it one step (``tick``). Both
    :class:`~algroww.domain.live.LiveRuntime` and
    :class:`~algroww.domain.live.MultiStrategyLiveRuntime` satisfy this structurally, so
    single- versus multi-strategy is a wiring choice the runner never sees.
    """

    def preflight(self) -> None: ...

    def tick(self) -> TickReport: ...


class SessionSchedule(Protocol):
    """Decides *when* the next tick happens — the cadence, isolated from the loop.

    ``next_tick`` is asked for the next instant strictly after ``after`` at which the
    session should act, or ``None`` to signal the session is complete (a bounded run has
    reached its end). Keeping cadence behind a port lets a daily-after-close rhythm, an
    intraday rhythm, or a fixed-count test schedule all drive the same runner without
    changing it, and keeps market-calendar logic out of the run loop.
    """

    def next_tick(self, after: datetime) -> datetime | None: ...


class Sleeper(Protocol):
    """Waits until a wall-clock instant — the one place the loop blocks.

    Injected so the wait is a seam: production sleeps for real, tests advance a fake clock
    instantly, and neither the runner nor its tests ever call ``time.sleep`` against the
    real world. A sleeper waits; it makes no decisions.
    """

    def sleep_until(self, moment: datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class SessionOutcome:
    """The honest result of a whole session (doc 01 §11).

    ``ticks`` counts the steps that actually ran. ``halted`` is ``True`` when the session
    stopped on a fail-safe (a raised error or a halted report) rather than reaching the end
    of its schedule; ``halt_reason`` carries why. ``reports`` preserves every
    :class:`~algroww.domain.live.TickReport` the session produced, in order, so a caller can
    reconstruct exactly what happened without re-running anything.
    """

    ticks: int
    halted: bool
    halt_reason: str = ""
    reports: Sequence[TickReport] = ()


class WallClockSleeper:
    """A :class:`Sleeper` that waits real seconds against an injected clock.

    Computes the remaining wait from ``clock.now()`` rather than ``datetime.now()`` so it
    honours the same time source the rest of the system does (doc 09 §4.3); a moment already
    in the past is a no-op, never a negative sleep.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def sleep_until(self, moment: datetime) -> None:
        remaining = (moment - self._clock.now()).total_seconds()
        if remaining > 0:
            _time.sleep(remaining)


class DailyAfterCloseSchedule:
    """Ticks once per trading day, at the NSE close (doc 06 §5.2).

    Matches the v1 rebalance cadence: a daily strategy decides on completed daily bars, so
    the session acts once each day just after the 15:30 IST close, when that day's bar is
    final and visible under the point-in-time contract. ``next_tick`` returns the next close
    strictly after the given instant, rolling forward over weekends.

    Bounds keep a run finite: ``max_sessions`` caps the number of ticks and ``end_date`` caps
    the last trading day; with neither, the schedule runs indefinitely (the real
    continuously-operating case). The two bounds are independent — whichever is reached
    first ends the session.

    **Designed-for extension.** The weekend roll is a naive Saturday/Sunday skip; the NSE
    trading-holiday calendar (Republic Day, Diwali, ad-hoc closures) is deliberately deferred
    (doc 06 §11). Until it is wired, the schedule can propose a tick on a market holiday; the
    tick itself fails safe (no fresh bar -> no target), so the gap is a missed cadence, never
    a wrong trade. The holiday calendar belongs behind this same port when it lands.
    """

    def __init__(
        self,
        *,
        max_sessions: int | None = None,
        end_date: date | None = None,
    ) -> None:
        self._max_sessions = max_sessions
        self._end_date = end_date
        self._issued = 0

    def next_tick(self, after: datetime) -> datetime | None:
        if self._max_sessions is not None and self._issued >= self._max_sessions:
            return None
        candidate = self._next_close_strictly_after(after)
        if self._end_date is not None and candidate.date() > self._end_date:
            return None
        self._issued += 1
        return candidate

    @staticmethod
    def _next_close_strictly_after(after: datetime) -> datetime:
        local = after.astimezone(_IST)
        close_today = datetime.combine(local.date(), _NSE_CLOSE, tzinfo=_IST)
        candidate = close_today if local < close_today else close_today + timedelta(days=1)
        while candidate.weekday() >= _SATURDAY:
            candidate += timedelta(days=1)
        return candidate


@dataclass
class _RunState:
    """The mutable tally a single :meth:`SessionRunner.run` accumulates."""

    ticks: int = 0
    reports: list[TickReport] = field(default_factory=list)


class SessionRunner:
    """Drives a :class:`LiveSession` on a schedule with fail-safe halts (doc 01 §4.13).

    Assembles the cadence (``schedule``), the wait (``sleeper``), and the time source
    (``clock``) around a session, and optionally observes through a ``logger`` and alerts an
    operator through an ``alert_channel``. It adds cadence and fail-safe supervision and
    nothing else — every trading decision stays inside the session's ``tick``.
    """

    def __init__(
        self,
        *,
        session: LiveSession,
        clock: Clock,
        schedule: SessionSchedule,
        sleeper: Sleeper,
        logger: Logger | None = None,
        alert_channel: AlertChannel | None = None,
    ) -> None:
        self._session = session
        self._clock = clock
        self._schedule = schedule
        self._sleeper = sleeper
        self._logger = logger
        self._alerts = alert_channel

    def run(self) -> SessionOutcome:
        """Run pre-flight, then tick on the schedule until it ends or a fail-safe fires."""
        state = _RunState()
        try:
            self._session.preflight()
        except AlgrowwError as exc:
            return self._fail_safe(state, "preflight", exc)
        self._log("session.preflight_ok")

        while True:
            next_at = self._schedule.next_tick(after=self._clock.now())
            if next_at is None:
                self._log("session.complete", ticks=state.ticks)
                return SessionOutcome(
                    ticks=state.ticks,
                    halted=False,
                    reports=tuple(state.reports),
                )
            self._sleeper.sleep_until(next_at)
            try:
                report = self._session.tick()
            except AlgrowwError as exc:
                return self._fail_safe(state, "tick", exc)
            state.ticks += 1
            state.reports.append(report)
            self._log(
                "session.tick",
                as_of=report.as_of,
                rejected=report.rejection is not None,
                halted=report.halted,
            )
            if report.halted:
                return self._halt(state, report.halt_reason)

    def _fail_safe(self, state: _RunState, phase: str, exc: AlgrowwError) -> SessionOutcome:
        reason = f"{phase} raised {type(exc).__name__}: {exc}"
        if self._logger is not None:
            self._logger.error("session.fail_safe_halt", phase=phase, error=str(exc))
        self._alert(f"session halted ({phase}): {exc}")
        return SessionOutcome(
            ticks=state.ticks,
            halted=True,
            halt_reason=reason,
            reports=tuple(state.reports),
        )

    def _halt(self, state: _RunState, reason: str) -> SessionOutcome:
        self._log("session.halted_report", reason=reason)
        self._alert(f"session halted: {reason}")
        return SessionOutcome(
            ticks=state.ticks,
            halted=True,
            halt_reason=reason,
            reports=tuple(state.reports),
        )

    def _log(self, event: str, **fields: object) -> None:
        if self._logger is not None:
            self._logger.info(event, **fields)

    def _alert(self, message: str) -> None:
        if self._alerts is not None:
            self._alerts.send(message)
