"""Upstox-adapter-specific behaviour (doc 06 §5.2): the parts the shared broker
contract suite does not reach — vendor-neutral error translation, the pre-market
OAuth refresh's fail-safe posture, declared capabilities, cumulative-fill de-duplication,
and the preflight safety net where an unauthenticated session halts through the neutral
port. The contract suite (test_broker_contract.py) already pins that the adapter satisfies
the Broker contract over a fake transport; here we exercise the translation seam directly.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from algroww.execution.broker import Fill, Order, OrderSide
from algroww.execution.upstox import (
    TransportError,
    TransportFailure,
    UpstoxBroker,
    VenueFill,
)
from algroww.foundation.core.errors import (
    BrokerAuthError,
    BrokerError,
    BrokerUnavailable,
    OrderRejected,
)
from algroww.foundation.core.identifiers import Symbol

_SYM = Symbol("INFY")
_WHEN = datetime(2024, 1, 2, 9, 15, tzinfo=UTC)


class _ProgrammableTransport:
    """A transport double primed to fail at a chosen stage or to report given fills."""

    def __init__(
        self,
        *,
        fail_at: str | None = None,
        error: TransportError | None = None,
        fills: Sequence[VenueFill] = (),
        book: Mapping[Symbol, int] | None = None,
    ) -> None:
        self._fail_at = fail_at
        self._error = error if error is not None else TransportError(TransportFailure.UNAVAILABLE)
        self._fills = list(fills)
        self._book = dict(book) if book is not None else {}
        self.placed: list[Order] = []

    def _maybe(self, stage: str) -> None:
        if self._fail_at == stage:
            raise self._error

    def refresh_token(self) -> None:
        self._maybe("refresh")

    def place_order(self, order: Order, submitted_at: datetime) -> str:
        self._maybe("place")
        self.placed.append(order)
        return f"UP-{len(self.placed)}"

    def poll_fills(self, as_of: datetime) -> Sequence[VenueFill]:
        self._maybe("poll")
        return list(self._fills)

    def positions(self) -> Mapping[Symbol, int]:
        self._maybe("positions")
        return dict(self._book)


def _fill(order_id: str = "UP-1", quantity: int = 10) -> VenueFill:
    return VenueFill(
        order_id=order_id,
        fill=Fill(
            symbol=_SYM,
            side=OrderSide.BUY,
            quantity=quantity,
            price=Decimal("102"),
            fill_time=_WHEN,
        ),
    )


# --- Declared capabilities (ADR-0001) --------------------------------------
def test_upstox_declares_its_rich_order_types_as_capabilities() -> None:
    broker = UpstoxBroker(_ProgrammableTransport())
    caps = broker.capabilities
    assert caps.good_till_triggered is True
    assert caps.cover_order is True
    assert caps.bracket_order is True


# --- Neutral error translation (doc 06 §5.2) --------------------------------
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (TransportFailure.AUTH, BrokerAuthError),
        (TransportFailure.UNAVAILABLE, BrokerUnavailable),
        (TransportFailure.REJECTED, OrderRejected),
    ],
)
def test_transport_failures_translate_to_the_neutral_taxonomy(
    failure: TransportFailure, expected: type[BrokerError]
) -> None:
    # A placement failure surfaces as the mapped neutral error, never an Upstox code.
    transport = _ProgrammableTransport(fail_at="place", error=TransportError(failure))
    broker = UpstoxBroker(transport)
    with pytest.raises(expected):
        broker.submit(Order(_SYM, OrderSide.BUY, 10), _WHEN)


def test_an_unclassified_transport_failure_maps_to_the_base_broker_error() -> None:
    # An adapter that cannot classify a failure still fails safe, as the base type.
    transport = _ProgrammableTransport(fail_at="place", error=TransportError(None))
    broker = UpstoxBroker(transport)
    with pytest.raises(BrokerError) as info:
        broker.submit(Order(_SYM, OrderSide.BUY, 10), _WHEN)
    # Specifically the base type, not one of the classified subclasses.
    assert type(info.value) is BrokerError


def test_a_poll_failure_translates_at_the_boundary() -> None:
    transport = _ProgrammableTransport(
        fail_at="poll", error=TransportError(TransportFailure.UNAVAILABLE)
    )
    broker = UpstoxBroker(transport)
    with pytest.raises(BrokerUnavailable):
        broker.execute_pending(as_of=_WHEN)


# --- OAuth pre-market refresh, fail-safe (doc 06 §5.2) ----------------------
def test_refresh_session_succeeds_on_a_healthy_transport() -> None:
    UpstoxBroker(_ProgrammableTransport()).refresh_session()  # no raise


def test_a_failed_token_refresh_is_a_fail_safe_halt() -> None:
    transport = _ProgrammableTransport(
        fail_at="refresh", error=TransportError(TransportFailure.AUTH)
    )
    with pytest.raises(BrokerAuthError):
        UpstoxBroker(transport).refresh_session()


def test_a_stale_token_halts_the_generic_readiness_probe() -> None:
    # The safety net: even without the proactive refresh, the Live Runtime's preflight
    # probes broker readiness via positions(), which routes through the same transport
    # and so surfaces an unauthenticated session as BrokerAuthError through the neutral
    # port — no Upstox knowledge needed upstream (doc 06 §5.2).
    transport = _ProgrammableTransport(
        fail_at="positions", error=TransportError(TransportFailure.AUTH)
    )
    with pytest.raises(BrokerAuthError):
        UpstoxBroker(transport).positions()


# --- Lifecycle bookkeeping and de-duplication -------------------------------
def test_a_placed_order_is_tracked_until_it_fills() -> None:
    transport = _ProgrammableTransport()
    broker = UpstoxBroker(transport)
    order = Order(_SYM, OrderSide.BUY, 10)
    broker.submit(order, _WHEN)
    assert broker.has_pending() is True
    assert tuple(broker.unfilled()) == (order,)
    # The venue now reports the fill against the id it assigned at placement.
    transport._fills = [_fill("UP-1")]
    fills = list(broker.execute_pending(as_of=_WHEN))
    assert len(fills) == 1
    assert broker.has_pending() is False
    assert tuple(broker.unfilled()) == ()


def test_a_cumulatively_reported_fill_is_not_double_counted() -> None:
    # A real venue re-reports a growing fill state; the adapter de-dupes by order id so
    # a second poll of the same cumulative report yields nothing new (doc 06 §6).
    transport = _ProgrammableTransport(fills=[_fill("UP-1")])
    broker = UpstoxBroker(transport)
    broker.submit(Order(_SYM, OrderSide.BUY, 10), _WHEN)
    assert len(list(broker.execute_pending(as_of=_WHEN))) == 1
    assert list(broker.execute_pending(as_of=_WHEN)) == []


def test_positions_are_read_from_the_venue() -> None:
    # Positions are the venue's truth (doc 06 §6), read straight through, not mirrored.
    transport = _ProgrammableTransport(book={_SYM: 10})
    assert dict(UpstoxBroker(transport).positions()) == {_SYM: 10}
