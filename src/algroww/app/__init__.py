"""The application ring — the outermost orchestration layer (doc 01 §4.13).

Everything below this package is a *capability*: the domain runtimes decide and route
one tick, the data and execution edges talk to the outside world, and the foundation
supplies clocks, config, secrets, and observation. None of them owns *when* a live
session runs, for how long, or what to do when a tick fails — that is an operational
concern that lives strictly *above* the tick, and it lives here.

``algroww.app`` is a peer of the composition root in privilege: it may import from
``domain``, ``data``, ``execution``, and ``foundation`` to assemble and drive a running
system. Nothing imports *from* ``app`` — it is a sink, never a dependency, so the core
stays testable and reusable without dragging a run loop behind it.
"""

from __future__ import annotations

from algroww.app.bootstrap import (
    UpstoxAppCredentials,
    UpstoxLiveWiring,
    UpstoxSession,
    build_upstox_session,
)
from algroww.app.session import (
    DailyAfterCloseSchedule,
    LiveSession,
    SessionOutcome,
    SessionRunner,
    SessionSchedule,
    Sleeper,
    WallClockSleeper,
)

__all__ = [
    "DailyAfterCloseSchedule",
    "LiveSession",
    "SessionOutcome",
    "SessionRunner",
    "SessionSchedule",
    "Sleeper",
    "UpstoxAppCredentials",
    "UpstoxLiveWiring",
    "UpstoxSession",
    "WallClockSleeper",
    "build_upstox_session",
]
