"""The event-bus contract and a deterministic in-process implementation
(doc 09 §4.4; doc 01 §6).

Core Infrastructure owns the *bus*, not the *events' meaning*. The bus is the
mechanism by which decoupled consumers react to occurrences (bar received,
signal generated, order filled, risk breached) without producers knowing about
them. The semantics of any given event belong to the subsystem that defines it;
the bus only guarantees delivery and — crucially for research — deterministic
ordering.

:class:`InProcessEventBus` dispatches synchronously: handlers for an event's
exact type are invoked in subscription order, and events are processed in publish
order. That determinism is what lets a backtest replay identically under the
simulated clock (doc 03 §5-6).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, TypeVar

Event = object
Handler = Callable[[object], None]

_E = TypeVar("_E")


class EventBus(Protocol):
    """A publish/subscribe channel for decoupled, reactive communication.

    This is one of exactly three sanctioned inter-module channels (doc 01 §10);
    it is never a back door for passing data that belongs on a contract call.
    """

    def subscribe(self, event_type: type[_E], handler: Callable[[_E], None]) -> None: ...

    def publish(self, event: object) -> None: ...


class InProcessEventBus:
    """Synchronous, single-process event bus with deterministic ordering.

    Delivery is exact-type: a handler registered for type ``T`` receives events
    whose ``type(event) is T`` (subtype fan-out is intentionally omitted in v1 to
    keep ordering trivially deterministic and legible). Handlers run in the order
    they subscribed; events dispatch in the order they were published.
    """

    def __init__(self) -> None:
        self._handlers: dict[type, list[Handler]] = {}

    def subscribe(self, event_type: type[_E], handler: Callable[[_E], None]) -> None:
        self._handlers.setdefault(event_type, []).append(handler)  # type: ignore[arg-type]

    def publish(self, event: object) -> None:
        for handler in self._handlers.get(type(event), ()):
            handler(event)
