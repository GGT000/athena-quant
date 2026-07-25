"""Monitoring tests (doc 09 §7): health aggregation and the signal-only
kill-switch discipline (signals + alerts, never trades).
"""

from __future__ import annotations

from algroww.foundation.monitoring.core import (
    HealthMonitor,
    HealthResult,
    HealthStatus,
    KillSwitchState,
)


class _StubCheck:
    def __init__(self, name: str, status: HealthStatus) -> None:
        self._name = name
        self._status = status

    @property
    def name(self) -> str:
        return self._name

    def check(self) -> HealthResult:
        return HealthResult(status=self._status)


class _RecordingKillSwitch:
    def __init__(self) -> None:
        self.reasons: list[str] = []

    def trip(self, reason: str) -> None:
        self.reasons.append(reason)


class _RecordingAlerts:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, message: str) -> None:
        self.messages.append(message)


def test_no_checks_is_healthy() -> None:
    assert HealthMonitor().check_all() is HealthStatus.HEALTHY


def test_aggregate_is_worst_status() -> None:
    monitor = HealthMonitor()
    monitor.register(_StubCheck("feeds", HealthStatus.HEALTHY))
    monitor.register(_StubCheck("driver", HealthStatus.DEGRADED))
    monitor.register(_StubCheck("process", HealthStatus.UNHEALTHY))
    assert monitor.check_all() is HealthStatus.UNHEALTHY


def test_unhealthy_signals_kill_switch_and_alerts() -> None:
    kill = _RecordingKillSwitch()
    alerts = _RecordingAlerts()
    monitor = HealthMonitor(kill_switch=kill, alert_channel=alerts)
    monitor.register(_StubCheck("process", HealthStatus.UNHEALTHY))
    status = monitor.evaluate()
    assert status is HealthStatus.UNHEALTHY
    assert len(kill.reasons) == 1
    assert len(alerts.messages) == 1


def test_degraded_does_not_signal_kill_switch() -> None:
    kill = _RecordingKillSwitch()
    monitor = HealthMonitor(kill_switch=kill)
    monitor.register(_StubCheck("driver", HealthStatus.DEGRADED))
    monitor.evaluate()
    assert kill.reasons == []


def test_evaluate_without_wired_ports_is_safe() -> None:
    monitor = HealthMonitor()
    monitor.register(_StubCheck("process", HealthStatus.UNHEALTHY))
    assert monitor.evaluate() is HealthStatus.UNHEALTHY  # must not raise


class _ReadOnlySwitch:
    """A minimal object exposing only the read-only kill-switch state surface."""

    def __init__(self, *, tripped: bool, reason: str) -> None:
        self._tripped = tripped
        self._reason = reason

    @property
    def is_tripped(self) -> bool:
        return self._tripped

    @property
    def reason(self) -> str:
        return self._reason


def test_kill_switch_state_is_a_read_only_view() -> None:
    # The read-only state port (doc 05 §5.5; doc 06 §7) exposes *only* observation —
    # is_tripped and reason — with no trip/reset authority. A consumer (the Execution
    # Engine) depends on this shape to obey a halt without being able to cause one.
    state: KillSwitchState = _ReadOnlySwitch(tripped=True, reason="drawdown breach")
    assert state.is_tripped is True
    assert state.reason == "drawdown breach"
    assert not hasattr(state, "trip")
    assert not hasattr(state, "reset")
