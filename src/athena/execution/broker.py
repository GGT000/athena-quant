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

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from athena.data.market_data import MarketDataPort
from athena.execution.costs import (
    CostBreakdown,
    CostModel,
    NoSlippage,
    SlippageModel,
    ZeroCostModel,
)
from athena.execution.primitives import OrderSide as OrderSide
from athena.execution.primitives import Segment
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import Symbol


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
    """Broker-agnostic order boundary (doc 06).

    ``submit`` accepts an order for execution; ``execute_pending`` advances the
    simulation to ``as_of`` and returns any fills that have become feasible by
    then. ``has_pending`` reports whether any accepted order has not yet filled,
    and ``unfilled`` returns those orders — so a driver can both assert its
    settlement invariants and surface orders that never filled, rather than let
    them vanish. A real broker adapter realises the same shape by placing orders on
    the venue and polling for fills; the port hides which world it is.
    """

    def submit(self, order: Order, submitted_at: datetime) -> None: ...

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]: ...

    def has_pending(self) -> bool: ...

    def unfilled(self) -> Sequence[Order]: ...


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

    Defaults are frictionless (:class:`NoSlippage`, :class:`ZeroCostModel`) so a
    broker can be constructed bare for tests that isolate the fill *timing*; a
    realistic run injects a fixed-bps slippage and the statutory cost model.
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
            fills.append(
                Fill(
                    symbol=entry.order.symbol,
                    side=side,
                    quantity=quantity,
                    price=price,
                    fill_time=quote.at,
                    charges=charges,
                )
            )
        self._pending = still_pending
        return fills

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
