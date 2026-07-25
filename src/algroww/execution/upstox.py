"""The Upstox live-broker adapter scaffold (doc 06 §5.2, §11 item 2; ADR-0001).

Upstox is the platform's first real-money adapter, and doc 06 §5.2/§11 is emphatic
about *how* it must be built: the broker-neutral contract
(:class:`~algroww.execution.broker.Broker`) and its shared contract tests already
exist (ADR-0001), so this adapter is written
*against that contract*, never allowed to reshape it. Everything Upstox-specific —
authentication, order/WebSocket semantics, rate limits, error mapping — is confined
here, behind a single injected **transport** seam.

**Why a transport port.** All venue I/O (HTTP requests, the OAuth token exchange, the
fill/position polling) is hidden behind :class:`UpstoxTransport`. The adapter contains
only *broker logic* — order-lifecycle bookkeeping, fill de-duplication, and the
translation of vendor failures into Algroww's neutral error taxonomy — and is therefore
fully testable against a fake transport with **zero network**, the same way the
Simulated Broker is testable with an in-memory feed. The concrete HTTP/WebSocket
transport (real Upstox REST + streaming, and the OAuth code-exchange that reads its
client credentials through the doc 09 §5.4 secrets mechanism) is a **deferred binding**:
it is a pure implementation of :class:`UpstoxTransport` with no new decisions, so it is
left to the operational phase rather than committed here as untestable, credentialled
code. This scaffold pins the shape and the safety behaviour; the wire is threaded later.

**Neutral error translation (doc 06 §5.2).** The transport raises a
:class:`TransportError` tagged with a vendor-neutral :class:`TransportFailure` category;
the adapter is the single boundary that maps it onto a
:class:`~algroww.foundation.core.errors.BrokerError`
subclass (``AUTH`` → :class:`BrokerAuthError`, ``UNAVAILABLE`` → :class:`BrokerUnavailable`,
``REJECTED`` → :class:`OrderRejected`) so the Execution Engine reasons about failures in
neutral terms and never sees an Upstox error code. An unclassifiable failure maps to the
base :class:`BrokerError` — still fail-safe, just unclassified.

**OAuth pre-market refresh, fail-safe (doc 06 §5.2).** Upstox OAuth tokens expire daily,
so this adapter owns a :meth:`refresh_session` step the operational startup runs before a
live session begins ticking; a failed refresh raises :class:`BrokerAuthError` — a fail-safe
halt, never a silent proceed into an unauthenticated session. The safety net is
belt-and-braces: even without the proactive refresh, the Live Runtime's generic
broker-readiness probe (``positions()`` in ``preflight()``) routes through the same
transport and so *also* surfaces a stale/absent token as :class:`BrokerAuthError`,
halting the session through the neutral port with no Upstox-specific knowledge upstream.

**Declared capabilities (ADR-0001).** Upstox offers richer order types than the minimal
contract — good-till-triggered, cover, and bracket orders — so it advertises them as
**declared adapter capabilities**. The v1 Execution Engine assumes none of them (it
places plain market orders that realise the target); the flags exist so a future optional
path can *read* whether the wired venue supports a richer type, never so the core depends
on one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from algroww.execution.broker import BrokerCapabilities, Fill, Order
from algroww.foundation.core.errors import (
    BrokerAuthError,
    BrokerError,
    BrokerUnavailable,
    OrderRejected,
)
from algroww.foundation.core.identifiers import Symbol


class TransportFailure(StrEnum):
    """The vendor-neutral *shape* of a transport failure (doc 06 §5.2).

    The transport classifies every venue failure into one of these before it ever
    reaches the adapter, so the mapping to Algroww's neutral :class:`BrokerError`
    taxonomy is a single, total translation — no Upstox HTTP status or error code
    leaks past the transport seam.
    """

    AUTH = "auth"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"


class TransportError(Exception):
    """A venue interaction failed, tagged with its neutral category (doc 06 §5.2).

    ``failure`` is ``None`` when the transport could not classify the failure; the
    adapter maps that to the base :class:`BrokerError` (fail-safe but unclassified),
    exactly as the error taxonomy prescribes.
    """

    def __init__(self, failure: TransportFailure | None = None, message: str = "") -> None:
        super().__init__(message or (failure.value if failure is not None else "transport error"))
        self.failure = failure


@dataclass(frozen=True, slots=True)
class VenueFill:
    """A fill the venue reports against one of *our* orders (doc 06 §6).

    A real venue reports executions keyed by the order id it assigned at placement, so
    the adapter matches fills to the orders it is tracking by that id — the honest,
    identity-based bookkeeping a symbol/quantity heuristic could never be. ``order_id``
    is the opaque venue handle :meth:`UpstoxTransport.place_order` returned.
    """

    order_id: str
    fill: Fill


@runtime_checkable
class UpstoxTransport(Protocol):
    """The single venue-I/O seam every Upstox network interaction passes through.

    A concrete implementation performs real HTTP/WebSocket calls against Upstox and the
    OAuth token exchange; a test double implements the same four operations in memory.
    Each operation raises :class:`TransportError` (pre-classified) on failure so the
    adapter above stays free of vendor error codes. ``poll_fills`` reports venue-known
    executions *cumulatively* — the adapter de-duplicates by order id — mirroring how a
    real venue reports a growing fill state rather than a delta.
    """

    def refresh_token(self) -> None:
        """Perform the pre-market OAuth refresh; raise ``TransportError`` on failure."""
        ...

    def place_order(self, order: Order, submitted_at: datetime) -> str:
        """Place ``order`` on the venue and return the venue-assigned order id."""
        ...

    def poll_fills(self, as_of: datetime) -> Sequence[VenueFill]:
        """Return venue-reported fills known as of ``as_of`` (cumulative)."""
        ...

    def positions(self) -> Mapping[Symbol, int]:
        """Return the venue's authoritative net position book (doc 06 §6)."""
        ...


_TRANSLATION: dict[TransportFailure, type[BrokerError]] = {
    TransportFailure.AUTH: BrokerAuthError,
    TransportFailure.UNAVAILABLE: BrokerUnavailable,
    TransportFailure.REJECTED: OrderRejected,
}


class UpstoxBroker:
    """The Upstox adapter: broker logic over an injected :class:`UpstoxTransport`.

    Satisfies the neutral :class:`~algroww.execution.broker.Broker` contract — and so
    passes the shared broker contract-test suite — while confining every Upstox
    peculiarity to the transport below it and the error translation within it. The
    adapter owns only what is genuinely broker logic: it tracks each placed order by its
    venue id so :meth:`has_pending` and :meth:`unfilled` are answered from real
    outstanding state, and it de-duplicates cumulative venue fill reports so a re-poll
    never double-counts a fill. Positions are read straight from the venue (the source of
    truth, doc 06 §6), not mirrored locally, so reconciliation diffs against real holdings.
    """

    def __init__(self, transport: UpstoxTransport) -> None:
        self._transport = transport
        # Orders placed on the venue and not yet known-filled, keyed by venue order id.
        self._pending: dict[str, Order] = {}
        # Venue order ids already reported filled — the de-dupe guard against a venue
        # re-reporting a cumulative fill state on a subsequent poll.
        self._settled: set[str] = set()

    @property
    def capabilities(self) -> BrokerCapabilities:
        """Upstox declares its richer order types as adapter-only capabilities (ADR-0001)."""
        return BrokerCapabilities(
            good_till_triggered=True,
            cover_order=True,
            bracket_order=True,
        )

    def refresh_session(self) -> None:
        """Run the pre-market OAuth refresh; fail safe on an unauthenticated session.

        The operational startup calls this before a live session begins ticking (doc 06
        §5.2). A failed refresh is a fail-safe halt — :class:`BrokerAuthError`, never a
        silent proceed onto a stale or absent token.
        """
        try:
            self._transport.refresh_token()
        except TransportError as exc:
            raise self._translate(exc) from exc

    def submit(self, order: Order, submitted_at: datetime) -> None:
        try:
            order_id = self._transport.place_order(order, submitted_at)
        except TransportError as exc:
            raise self._translate(exc) from exc
        self._pending[order_id] = order

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]:
        try:
            reported = self._transport.poll_fills(as_of)
        except TransportError as exc:
            raise self._translate(exc) from exc
        fills: list[Fill] = []
        for venue_fill in reported:
            if venue_fill.order_id in self._settled:
                # A cumulative re-report of a fill already recorded; never re-count it.
                continue
            self._settled.add(venue_fill.order_id)
            self._pending.pop(venue_fill.order_id, None)
            fills.append(venue_fill.fill)
        return fills

    def positions(self) -> Mapping[Symbol, int]:
        """The venue's authoritative net position book (doc 06 §6)."""
        try:
            return dict(self._transport.positions())
        except TransportError as exc:
            raise self._translate(exc) from exc

    def has_pending(self) -> bool:
        return bool(self._pending)

    def unfilled(self) -> Sequence[Order]:
        return tuple(self._pending.values())

    @staticmethod
    def _translate(exc: TransportError) -> BrokerError:
        # The one boundary where a vendor failure becomes a neutral one (doc 06 §5.2).
        # An unclassified failure maps to the base BrokerError — still fail-safe.
        cls: type[BrokerError] = (
            _TRANSLATION.get(exc.failure, BrokerError) if exc.failure is not None else BrokerError
        )
        return cls(str(exc))
