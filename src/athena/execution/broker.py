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
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from athena.data.market_data import MarketDataPort
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import Symbol


class OrderSide(StrEnum):
    """Direction of an order."""

    BUY = "buy"
    SELL = "sell"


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
    """The record of an order executing at a price and time."""

    symbol: Symbol
    side: OrderSide
    quantity: int
    price: Decimal
    fill_time: datetime


@dataclass(frozen=True, slots=True)
class _PendingOrder:
    order: Order
    submitted_at: datetime


class Broker(Protocol):
    """Broker-agnostic order boundary (doc 06).

    ``submit`` accepts an order for execution; ``execute_pending`` advances the
    simulation to ``as_of`` and returns any fills that have become feasible by
    then. A real broker adapter realises the same shape by placing orders on the
    venue and polling for fills; the port hides which world it is.
    """

    def submit(self, order: Order, submitted_at: datetime) -> None: ...

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]: ...


class SimulatedBroker:
    """A deterministic, order-driven broker for backtests (doc 03 §7).

    Holds a :class:`MarketDataPort` to price fills. Each pending order fills at the
    first session open strictly after it was submitted, once that open has been
    reached (``open_time <= as_of``). Slippage is a fixed number of basis points
    applied against the trade direction — buys fill above, sells below the opening
    print — which is deterministic and makes robustness stress-testing trivial
    (doc 03 §13). A volume/volatility-scaled model is a designed-for fast-follow
    behind this same adapter.
    """

    _BPS = Decimal(10_000)

    def __init__(self, market_data: MarketDataPort, *, slippage_bps: Decimal = Decimal(0)) -> None:
        if slippage_bps < 0:
            raise ContractViolation("slippage_bps must be non-negative")
        self._market_data = market_data
        self._slippage_bps = slippage_bps
        self._pending: list[_PendingOrder] = []

    def submit(self, order: Order, submitted_at: datetime) -> None:
        self._pending.append(_PendingOrder(order=order, submitted_at=submitted_at))

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]:
        fills: list[Fill] = []
        still_pending: list[_PendingOrder] = []
        for entry in self._pending:
            quote = self._market_data.first_open_after(entry.order.symbol, entry.submitted_at)
            if quote is None or quote.at > as_of:
                # No fill opportunity has been reached yet; keep waiting.
                still_pending.append(entry)
                continue
            fills.append(
                Fill(
                    symbol=entry.order.symbol,
                    side=entry.order.side,
                    quantity=entry.order.quantity,
                    price=self._apply_slippage(entry.order.side, quote.price),
                    fill_time=quote.at,
                )
            )
        self._pending = still_pending
        return fills

    def _apply_slippage(self, side: OrderSide, reference: Decimal) -> Decimal:
        adjustment = reference * self._slippage_bps / self._BPS
        return reference + adjustment if side is OrderSide.BUY else reference - adjustment
