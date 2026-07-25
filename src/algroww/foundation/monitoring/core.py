"""System-Health Monitoring (doc 09 §7).

Operational observability only: watch data feeds, the driver's ticking, and
process health, and *signal* on failure. Two hard boundaries define it:

- **Operational, not strategy.** It watches *technical* health (feeds arriving,
  driver ticking, error rates), never a strategy's live-vs-expected behaviour —
  that is *surveillance*, a Research-ring subsystem that reads the knowledge base
  (doc 01 §4.19). Keeping it out of the foundation preserves "depends on nothing
  above".
- **Signals; never trades.** It can raise alerts and *signal* the kill-switch on
  operational failure, but it never places or cancels orders itself. The Risk
  Engine owns the kill-switch and its trip/reset semantics (doc 05 §5.5); the
  Execution Engine obeys the halt (doc 06 §11). The component that watches is not
  the component that acts.

The concrete alerting channel(s) and specific checks are a deferred build-phase
decision (doc 09 §12 item 3); the ports here keep those out of the mechanism.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol


class HealthStatus(IntEnum):
    """Operational health, ordered so the worst status aggregates upward."""

    HEALTHY = 0
    DEGRADED = 1
    UNHEALTHY = 2


@dataclass(frozen=True, slots=True)
class HealthResult:
    """The outcome of one health check."""

    status: HealthStatus
    detail: str = ""


class HealthCheck(Protocol):
    """A single operational liveness/health probe (doc 09 §7.2)."""

    @property
    def name(self) -> str: ...

    def check(self) -> HealthResult: ...


class KillSwitchSignal(Protocol):
    """The signal-only kill-switch port (doc 09 §7.3).

    Monitoring depends on *this*, not on the Risk Engine's concrete kill-switch,
    so the foundation never reaches upward. An implementation (owned by the Risk
    Engine, doc 05) receives the trip and performs the actual halt.
    """

    def trip(self, reason: str) -> None: ...


class KillSwitchState(Protocol):
    """The read-only kill-switch *state* port (doc 05 §5.5; doc 06 §7).

    Where :class:`KillSwitchSignal` lets Monitoring *trip* the switch, this port
    lets a consumer *observe* whether trading is halted, without the authority to
    trip or reset it. The Execution Engine depends on this so it can obey a halt
    independently of the Risk gate ("execution does not get a vote", doc 06 §7)
    while staying in its own ring — it never imports the Risk Engine's concrete
    :class:`~algroww.domain.risk.KillSwitch`, which satisfies this shape
    structurally. Reset remains human-only and lives on the concrete switch.
    """

    @property
    def is_tripped(self) -> bool: ...

    @property
    def reason(self) -> str: ...


class AlertChannel(Protocol):
    """Delivers operational alerts to the single operator (doc 09 §7.5).

    Concrete delivery (email/Telegram/Slack/CLI) is deferred build-phase tooling
    (doc 09 §12 item 6); Monitoring depends only on this port.
    """

    def send(self, message: str) -> None: ...


class HealthMonitor:
    """Registers health checks and aggregates their status (doc 09 §7).

    On an aggregate ``UNHEALTHY`` it *signals* the kill-switch (if one is wired)
    and raises an alert (if a channel is wired) — it never trades. Monitoring is
    not a dependency of the core domain: the core runs without it, and it
    observes from outside (doc 09 §7.4).
    """

    def __init__(
        self,
        *,
        kill_switch: KillSwitchSignal | None = None,
        alert_channel: AlertChannel | None = None,
    ) -> None:
        self._checks: list[HealthCheck] = []
        self._kill_switch = kill_switch
        self._alert_channel = alert_channel

    def register(self, check: HealthCheck) -> None:
        self._checks.append(check)

    def check_all(self) -> HealthStatus:
        """Run every check and return the worst status observed."""
        overall = HealthStatus.HEALTHY
        for check in self._checks:
            result = check.check()
            overall = max(overall, result.status)
        return overall

    def evaluate(self) -> HealthStatus:
        """Run checks and, on failure, signal and alert — but never trade."""
        status = self.check_all()
        if status is HealthStatus.UNHEALTHY:
            if self._alert_channel is not None:
                self._alert_channel.send("system health is UNHEALTHY")
            if self._kill_switch is not None:
                self._kill_switch.trip("system-health monitor: UNHEALTHY")
        return status
