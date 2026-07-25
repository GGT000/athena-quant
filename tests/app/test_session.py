"""Session run-loop tests — cadence and fail-safe supervision above the tick (doc 01 §4.13).

These prove the :class:`SessionRunner` adds exactly one thing to the Live Runtime — a
scheduled, supervised cadence — and nothing else. The headline properties: pre-flight runs
once before any tick; a bounded schedule drives exactly its count of ticks and then stops
cleanly; a raised error (stale clock, broker, data) or a halted report stops the session
fail-safe and alerts; a risk rejection is normal and does not halt; the runner blocks only
through the injected sleeper (never real time); and a real :class:`LiveRuntime` satisfies the
session seam and runs end-to-end through the runner. Time is a fake, injected clock advanced
by a recording sleeper, so the whole suite is deterministic with no wall-clock sleeping.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

from algroww.app.session import (
    DailyAfterCloseSchedule,
    LiveSession,
    SessionOutcome,
    SessionRunner,
    Sleeper,
    WallClockSleeper,
)
from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.domain.live import LiveRuntime, TickReport
from algroww.domain.portfolio import PortfolioEngine, WeightedConstructor
from algroww.domain.risk import RiskEngine
from algroww.domain.strategy import BuyAndHoldStrategy
from algroww.execution.broker import SimulatedBroker
from algroww.foundation.core.errors import BrokerAuthError, ClockError
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.logging.core import CorrelationContext, RecordingSink, StructuredLogger

_INSTANTS = [datetime(2024, 1, day, 15, 30, tzinfo=UTC) for day in (1, 2, 3)]


# --- deterministic fakes: a settable clock, an advancing sleeper, a scripted session ---
class _FakeClock:
    """A clock whose time only changes when something sets it — never wall time."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def set(self, moment: datetime) -> None:
        self._now = moment


class _AdvancingSleeper:
    """A :class:`Sleeper` that records every wait and advances the fake clock to it.

    This makes ``clock.now()`` after a sleep equal the scheduled instant, exactly as a real
    sleep would, so the next schedule query is asked from the right time — with zero real
    waiting.
    """

    def __init__(self, clock: _FakeClock) -> None:
        self._clock = clock
        self.waits: list[datetime] = []

    def sleep_until(self, moment: datetime) -> None:
        self.waits.append(moment)
        self._clock.set(moment)


class _RecordingAlerts:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, message: str) -> None:
        self.messages.append(message)


class _FixedSchedule:
    """Yields a fixed list of instants, then ``None`` — a bounded test cadence."""

    def __init__(self, instants: Sequence[datetime]) -> None:
        self._instants = list(instants)
        self._index = 0

    def next_tick(self, after: datetime) -> datetime | None:
        if self._index >= len(self._instants):
            return None
        moment = self._instants[self._index]
        self._index += 1
        return moment


class _ScriptedSession:
    """A :class:`LiveSession` fake that replays scripted tick outcomes.

    ``preflight_error`` makes pre-flight raise; ``tick_error_at`` makes the tick at that
    zero-based index raise ``ClockError``; otherwise it returns the next scripted report.
    Counters let a test assert how many times each seam was touched.
    """

    def __init__(
        self,
        reports: Sequence[TickReport],
        *,
        preflight_error: Exception | None = None,
        tick_error_at: int | None = None,
    ) -> None:
        self._reports = list(reports)
        self._preflight_error = preflight_error
        self._tick_error_at = tick_error_at
        self.preflights = 0
        self.ticks = 0

    def preflight(self) -> None:
        self.preflights += 1
        if self._preflight_error is not None:
            raise self._preflight_error

    def tick(self) -> TickReport:
        index = self.ticks
        self.ticks += 1
        if self._tick_error_at is not None and index == self._tick_error_at:
            raise ClockError("live clock source went stale mid-session")
        return self._reports[index]


def _report(as_of: datetime, *, halted: bool = False, halt_reason: str = "") -> TickReport:
    return TickReport(as_of=as_of, halted=halted, halt_reason=halt_reason)


def _runner(
    session: LiveSession,
    schedule: _FixedSchedule,
    *,
    clock: _FakeClock | None = None,
    sleeper: Sleeper | None = None,
    alerts: _RecordingAlerts | None = None,
) -> SessionRunner:
    the_clock = clock if clock is not None else _FakeClock(datetime(2024, 1, 1, tzinfo=UTC))
    the_sleeper = sleeper if sleeper is not None else _AdvancingSleeper(the_clock)
    return SessionRunner(
        session=session,
        clock=the_clock,
        schedule=schedule,
        sleeper=the_sleeper,
        alert_channel=alerts,
    )


# --- 1. Happy path: pre-flight once, then exactly the scheduled number of ticks ---
def test_runs_preflight_once_then_every_scheduled_tick() -> None:
    session = _ScriptedSession([_report(k) for k in _INSTANTS])
    runner = _runner(session, _FixedSchedule(_INSTANTS))

    outcome = runner.run()

    assert session.preflights == 1
    assert session.ticks == len(_INSTANTS)
    assert outcome == SessionOutcome(
        ticks=len(_INSTANTS),
        halted=False,
        reports=tuple(_report(k) for k in _INSTANTS),
    )


# --- 2. The loop blocks only through the sleeper, at each scheduled instant ---
def test_waits_through_the_sleeper_at_each_scheduled_instant() -> None:
    session = _ScriptedSession([_report(k) for k in _INSTANTS])
    clock = _FakeClock(datetime(2024, 1, 1, tzinfo=UTC))
    sleeper = _AdvancingSleeper(clock)
    runner = _runner(session, _FixedSchedule(_INSTANTS), clock=clock, sleeper=sleeper)

    runner.run()

    assert sleeper.waits == _INSTANTS


# --- 3. A pre-flight failure halts before any tick and alerts ---
def test_preflight_failure_halts_before_any_tick() -> None:
    session = _ScriptedSession([], preflight_error=BrokerAuthError("stale access token"))
    alerts = _RecordingAlerts()
    runner = _runner(session, _FixedSchedule(_INSTANTS), alerts=alerts)

    outcome = runner.run()

    assert session.ticks == 0
    assert outcome.ticks == 0
    assert outcome.halted is True
    assert "preflight" in outcome.halt_reason
    assert "BrokerAuthError" in outcome.halt_reason
    assert len(alerts.messages) == 1


# --- 4. A raised error mid-session halts fail-safe with no retry ---
def test_a_raised_tick_error_halts_fail_safe() -> None:
    session = _ScriptedSession([_report(k) for k in _INSTANTS], tick_error_at=1)
    alerts = _RecordingAlerts()
    runner = _runner(session, _FixedSchedule(_INSTANTS), alerts=alerts)

    outcome = runner.run()

    # first tick ran; second raised and stopped the session (no third tick, no retry)
    assert session.ticks == 2
    assert outcome.ticks == 1
    assert outcome.halted is True
    assert "ClockError" in outcome.halt_reason
    assert len(outcome.reports) == 1
    assert len(alerts.messages) == 1


# --- 5. A halted report (kill-switch / broker) stops the session and alerts ---
def test_a_halted_report_stops_the_session() -> None:
    reports = [
        _report(_INSTANTS[0]),
        _report(_INSTANTS[1], halted=True, halt_reason="kill-switch tripped"),
        _report(_INSTANTS[2]),
    ]
    session = _ScriptedSession(reports)
    alerts = _RecordingAlerts()
    runner = _runner(session, _FixedSchedule(_INSTANTS), alerts=alerts)

    outcome = runner.run()

    assert session.ticks == 2  # stopped after the halted tick, never reached the third
    assert outcome.ticks == 2
    assert outcome.halted is True
    assert outcome.halt_reason == "kill-switch tripped"
    assert alerts.messages == ["session halted: kill-switch tripped"]


# --- 6. A risk rejection is normal control flow, not a halt ---
def test_a_rejection_does_not_halt_the_session() -> None:
    from algroww.domain.driving import RejectedTarget
    from algroww.domain.risk import RiskDecision, RiskVerdict

    verdict = RiskVerdict(
        decision=RiskDecision.REJECT,
        reasons=("gross exposure over limit",),
    )
    rejected = TickReport(
        as_of=_INSTANTS[1],
        rejection=RejectedTarget(as_of=_INSTANTS[1], verdict=verdict),
    )
    reports = [_report(_INSTANTS[0]), rejected, _report(_INSTANTS[2])]
    session = _ScriptedSession(reports)
    alerts = _RecordingAlerts()
    runner = _runner(session, _FixedSchedule(_INSTANTS), alerts=alerts)

    outcome = runner.run()

    assert session.ticks == len(_INSTANTS)  # ran through the rejection to the end
    assert outcome.halted is False
    assert outcome.reports[1].rejection is not None
    assert alerts.messages == []


# --- 7. An empty schedule runs pre-flight then completes with zero ticks ---
def test_empty_schedule_completes_after_preflight_with_no_ticks() -> None:
    session = _ScriptedSession([])
    runner = _runner(session, _FixedSchedule([]))

    outcome = runner.run()

    assert session.preflights == 1
    assert session.ticks == 0
    assert outcome == SessionOutcome(ticks=0, halted=False)


# --- 8. The logger observes without influencing control flow ---
def test_logger_records_the_session_without_altering_it() -> None:
    session = _ScriptedSession([_report(k) for k in _INSTANTS])
    clock = _FakeClock(datetime(2024, 1, 1, tzinfo=UTC))
    sink = RecordingSink()
    logger = StructuredLogger(sink, clock, CorrelationContext())
    runner = SessionRunner(
        session=session,
        clock=clock,
        schedule=_FixedSchedule(_INSTANTS),
        sleeper=_AdvancingSleeper(clock),
        logger=logger,
    )

    outcome = runner.run()

    assert outcome.ticks == len(_INSTANTS)  # logging changed nothing
    events = [record.event for record in sink.records]
    assert events[0] == "session.preflight_ok"
    assert events.count("session.tick") == len(_INSTANTS)
    assert events[-1] == "session.complete"


# --- DailyAfterCloseSchedule: cadence, weekend roll, and bounds ---
def test_daily_schedule_ticks_at_successive_nse_closes() -> None:
    schedule = DailyAfterCloseSchedule(max_sessions=3)
    start = datetime(2024, 1, 1, 6, 0, tzinfo=UTC)  # a Monday morning, well before close

    first = schedule.next_tick(after=start)
    assert first is not None
    second = schedule.next_tick(after=first)
    assert second is not None
    third = schedule.next_tick(after=second)
    assert third is not None

    # 15:30 IST == 10:00 UTC, each a strictly-later trading day
    assert first == datetime(2024, 1, 1, 10, 0, tzinfo=UTC)
    assert second == datetime(2024, 1, 2, 10, 0, tzinfo=UTC)
    assert third == datetime(2024, 1, 3, 10, 0, tzinfo=UTC)


def test_daily_schedule_rolls_over_the_weekend() -> None:
    schedule = DailyAfterCloseSchedule()
    friday_evening = datetime(2024, 1, 5, 12, 0, tzinfo=UTC)  # after Fri close (Jan 5 = Fri)

    nxt = schedule.next_tick(after=friday_evening)

    assert nxt is not None
    assert nxt.astimezone(UTC).date() == date(2024, 1, 8)  # the following Monday
    assert nxt.weekday() == 0


def test_daily_schedule_stops_at_max_sessions() -> None:
    schedule = DailyAfterCloseSchedule(max_sessions=1)
    start = datetime(2024, 1, 1, 6, 0, tzinfo=UTC)

    assert schedule.next_tick(after=start) is not None
    assert schedule.next_tick(after=start) is None


def test_daily_schedule_stops_after_end_date() -> None:
    schedule = DailyAfterCloseSchedule(end_date=date(2024, 1, 2))
    start = datetime(2024, 1, 2, 6, 0, tzinfo=UTC)

    first = schedule.next_tick(after=start)
    assert first is not None and first.astimezone(UTC).date() == date(2024, 1, 2)
    assert schedule.next_tick(after=first) is None  # Jan 3 is past the end date


# --- WallClockSleeper: a past moment is a no-op (never a negative sleep) ---
def test_wall_clock_sleeper_does_not_sleep_for_a_past_instant() -> None:
    clock = _FakeClock(datetime(2024, 1, 1, 12, 0, tzinfo=UTC))
    sleeper = WallClockSleeper(clock)

    # A moment already in the past must return immediately; if it slept this test would hang.
    sleeper.sleep_until(datetime(2024, 1, 1, 11, 0, tzinfo=UTC))


# --- Integration: a real LiveRuntime satisfies the session seam and runs end-to-end ---
def _bar(day: int) -> Bar:
    return Bar(
        symbol=Symbol("INFY"),
        session=date(2024, 1, day),
        open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
        close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
        open=Decimal("100"),
        high=Decimal("999"),
        low=Decimal("1"),
        close=Decimal("200"),
        volume=1000,
    )


class _RealLiveClock:
    """A live clock whose freshness always passes — the seam the runtime drives on."""

    def __init__(self, clock: _FakeClock) -> None:
        self._clock = clock

    def now(self) -> datetime:
        return self._clock.now()

    def assert_synced(self) -> None:
        return None


def test_runner_drives_a_real_live_runtime_end_to_end() -> None:
    data = InMemoryMarketData([_bar(day) for day in (1, 2, 3)])
    clock = _FakeClock(_INSTANTS[0])
    runtime = LiveRuntime(
        clock=_RealLiveClock(clock),
        market_data=data,
        strategy=BuyAndHoldStrategy(symbol=Symbol("INFY")),
        portfolio=PortfolioEngine(capital=Decimal(200_000), constructor=WeightedConstructor()),
        risk=RiskEngine(),
        broker=SimulatedBroker(data),
        universe=[Symbol("INFY")],
    )
    assert isinstance(runtime, LiveSession)  # structural conformance to the runner's seam

    runner = SessionRunner(
        session=runtime,
        clock=clock,
        schedule=_FixedSchedule(_INSTANTS),
        sleeper=_AdvancingSleeper(clock),
    )

    outcome = runner.run()

    assert outcome.halted is False
    assert outcome.ticks == len(_INSTANTS)
    assert all(isinstance(report, TickReport) for report in outcome.reports)
