"""Event-bus tests (doc 09 §4.4): deterministic ordering and exact-type delivery.
"""

from __future__ import annotations

from dataclasses import dataclass

from algroww.foundation.core.events import InProcessEventBus


@dataclass(frozen=True)
class _BarReceived:
    symbol: str


@dataclass(frozen=True)
class _OrderFilled:
    quantity: int


def test_handlers_fire_in_subscription_order() -> None:
    bus = InProcessEventBus()
    order: list[str] = []
    bus.subscribe(_BarReceived, lambda _e: order.append("first"))
    bus.subscribe(_BarReceived, lambda _e: order.append("second"))
    bus.publish(_BarReceived("INFY"))
    assert order == ["first", "second"]


def test_events_dispatch_in_publish_order() -> None:
    bus = InProcessEventBus()
    seen: list[str] = []
    bus.subscribe(_BarReceived, lambda e: seen.append(e.symbol))
    bus.publish(_BarReceived("A"))
    bus.publish(_BarReceived("B"))
    assert seen == ["A", "B"]


def test_delivery_is_by_exact_type() -> None:
    bus = InProcessEventBus()
    seen: list[str] = []
    bus.subscribe(_BarReceived, lambda _e: seen.append("bar"))
    bus.publish(_OrderFilled(10))  # no subscriber for this type
    assert seen == []


def test_publish_with_no_subscribers_is_silent() -> None:
    InProcessEventBus().publish(_BarReceived("X"))  # must not raise
