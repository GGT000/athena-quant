"""The broker port and an order-driven Simulated Broker (docs 03 §7, 06).

The :class:`Broker` port is the boundary the Execution Engine acts through. It is
deliberately broker-agnostic so that the same execution path serves backtest, paper, and
live by *swapping the adapter* (doc 01 §7 rule 6). The :class:`SimulatedBroker` is the
backtest adapter: it mirrors the port's shape and simulates fills against historical
market data, so paper/live can later reuse the identical execution path behind the same
contract (doc 03 §2).

The Simulated Broker realises the v1 fill convention — **decide-on-close / fill-at-next-open**
(doc 03 §4.2, §13): an order submitted at a decision instant fills at the *open of the next
session*, never at the price the decision was based on. This structural gap is what makes
the decision/execution separation impossible to violate by accident.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from algroww.data.market_data import MarketDataPort
from algroww.execution.costs import (
    CostBreakdown,
    CostModel,
    NoSlippage,
    SlippageModel,
    ZeroCostModel,
)
from algroww.execution.primitives import OrderSide as OrderSide
from algroww.execution.primitives import Segment
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol


@dataclass(frozen=True, slots=True)
class BrokerCapabilities:
    """Richer, adapter-declared features beyond the minimal broker contract (ADR-0001).

    The broker contract requires only a minimal set of broker-neutral primitives;
    anything richer that a specific venue offers — Upstox's good-till-triggered,
    cover, and bracket orders, for example — is a **declared adapter capability**,
    never assumed by the Execution Engine (doc 06 §5.2, §11). Every field defaults
    to ``False`` so a bare adapter (the Simulated Broker) advertises exactly the
    minimal contract; an adapter flips a flag on only for a feature it truly
    supports. The core may *read* these flags to decide whether an optional path is
    available, but the v1 execution path depends on none of them.
    """

    good_till_triggered: bool = False
    cover_order: bool = False
    bracket_order: bool = False


@dataclass(frozen=True, slots=True)
class Order:
    """An instruction to buy or sell a whole number of shares of one instrument.

    Orders are expressed in absolute shares — the output of portfolio sizing, not
    of a strategy (a strategy emits only relative intent, doc 04 §6).
    """

    symbol: Symbol
    side: OrderSide
    quantity: int

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ContractViolation("order quantity must be positive")


@dataclass(frozen=True, slots=True)
class Fill:
    """The record of an order executing at a price and time.

    ``charges`` is the itemised statutory cost of the fill (doc 03 §8) — the full
    economic record, not just the traded price. It defaults to a frictionless
    breakdown so a fill can be constructed in isolation, but the simulated (and,
    later, the real) broker always stamps the computed charges.
    """

    symbol: Symbol
    side: OrderSide
    quantity: int
    price: Decimal
    fill_time: datetime
    charges: CostBreakdown = field(default_factory=CostBreakdown.zero)


@dataclass(frozen=True, slots=True)
class _PendingOrder:
    order: Order
    submitted_at: datetime


class Broker(Protocol):
    """Broker-agnostic order boundary (doc 06 §5.2).

    The minimal, broker-neutral primitive set the Execution Engine acts through.
    ``submit`` accepts an order for execution; ``execute_pending`` advances/polls to
    ``as_of`` and returns the fills that have become known by then (the Simulated
    Broker *simulates* them; a live adapter *collects* venue-reported fills). The
    broker is the **source of truth for actual holdings** (doc 06 §6): ``positions``
    reports its authoritative net position book, which the Execution Engine diffs the
    approved target against. ``has_pending`` reports whether any accepted order has
    not yet filled, and ``unfilled`` returns those orders, so a driver can assert its
    settlement invariants and surface orders that never filled rather than let them
    vanish. ``capabilities`` declares any richer features the adapter offers beyond
    this minimal set (ADR-0001). A real adapter realises the same shape by placing
    orders on the venue, polling for fills, and reporting broker-held positions; the
    port hides which world it is.
    """

    def submit(self, order: Order, submitted_at: datetime) -> None: ...

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]: ...

    def positions(self) -> Mapping[Symbol, int]: ...

    def has_pending(self) -> bool: ...

    def unfilled(self) -> Sequence[Order]: ...

    @property
    def capabilities(self) -> BrokerCapabilities: ...


class SimulatedBroker:
    """A deterministic, order-driven broker for backtests (doc 03 §7).

    Holds a :class:`MarketDataPort` to price fills. Each pending order fills at the
    first session open strictly after it was submitted, once that open has been
    reached (``open_time <= as_of``). The fill's price comes from an injected
    :class:`SlippageModel` and its statutory :class:`CostBreakdown` from an injected
    :class:`CostModel`, so this adapter owns *realistic fill/cost simulation*
    (doc 01 §4.10) while the models themselves stay pluggable and versioned. The
    ``segment`` fixes which charge schedule applies; v1 is delivery, and per-order
    segments are the intraday fast-follow.

    As fills are generated they are applied to an internal **position book**, so the
    broker is the source of truth for actual holdings (doc 06 §6) in exactly the way
    a live adapter is: the Execution Engine diffs the target against
    :meth:`positions`, and reconciliation is trivially exact here because the book is
    deterministic. Being frictionless by default (:class:`NoSlippage`,
    :class:`ZeroCostModel`) lets a broker be constructed bare for tests that isolate
    fill *timing*; a realistic run injects a fixed-bps slippage and the statutory
    cost model.
    """

    def __init__(
        self,
        market_data: MarketDataPort,
        *,
        slippage: SlippageModel | None = None,
        costs: CostModel | None = None,
        segment: Segment = Segment.DELIVERY,
    ) -> None:
        self._market_data = market_data
        self._slippage: SlippageModel = slippage if slippage is not None else NoSlippage()
        self._costs: CostModel = costs if costs is not None else ZeroCostModel()
        self._segment = segment
        self._pending: list[_PendingOrder] = []
        self._positions: dict[Symbol, int] = {}

    @property
    def capabilities(self) -> BrokerCapabilities:
        """The Simulated Broker offers exactly the minimal contract (no rich types)."""
        return BrokerCapabilities()

    @property
    def cost_model_version(self) -> str:
        """The version of the wired cost model, for the run record (doc 03 §10)."""
        return self._costs.version

    @property
    def slippage_version(self) -> str:
        """The version of the wired slippage model, for the run record (doc 03 §13)."""
        return self._slippage.version

    def submit(self, order: Order, submitted_at: datetime) -> None:
        self._pending.append(_PendingOrder(order=order, submitted_at=submitted_at))

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]:
        # Fills are returned in submission order (pending orders are iterated in the
        # order they were accepted), so tests and Analytics can rely on a stable,
        # deterministic ordering rather than price priority.
        fills: list[Fill] = []
        still_pending: list[_PendingOrder] = []
        for entry in self._pending:
            quote = self._market_data.first_open_after(entry.order.symbol, entry.submitted_at)
            if quote is None or quote.at > as_of:
                # No fill opportunity has been reached yet; keep waiting.
                still_pending.append(entry)
                continue
            side = entry.order.side
            quantity = entry.order.quantity
            price = self._slippage.fill_price(side=side, reference=quote.price)
            # Charges are levied on the actually-executed value (post-slippage).
            charges = self._costs.charge(
                side=side, segment=self._segment, price=price, quantity=quantity
            )
            fill = Fill(
                symbol=entry.order.symbol,
                side=side,
                quantity=quantity,
                price=price,
                fill_time=quote.at,
                charges=charges,
            )
            fills.append(fill)
            # Apply the fill to the position book: the broker is the source of truth
            # for actual holdings (doc 06 §6), just as a live adapter would report.
            self._apply(fill)
        self._pending = still_pending
        return fills

    def _apply(self, fill: Fill) -> None:
        signed = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
        self._positions[fill.symbol] = self._positions.get(fill.symbol, 0) + signed

    def positions(self) -> Mapping[Symbol, int]:
        """The broker's authoritative net position book (doc 06 §6).

        Only non-flat holdings are reported; a symbol traded back to zero is
        omitted rather than reported as a zero position, so the diff the Execution
        Engine computes against this book is minimal.
        """
        return {symbol: quantity for symbol, quantity in self._positions.items() if quantity != 0}

    def has_pending(self) -> bool:
        """Whether any accepted order has not yet filled."""
        return bool(self._pending)

    def unfilled(self) -> Sequence[Order]:
        """The orders accepted but never filled, in submission order.

        A backtest whose calendar ends before an order's next-open opportunity
        leaves that order here. Surfacing it keeps "you tried to trade but the run
        ended first" an explicit outcome rather than a silently discarded intent.
        """
        return tuple(entry.order for entry in self._pending)
