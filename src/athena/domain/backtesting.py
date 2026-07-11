"""The Backtesting Engine — the research-mode *driver* over simulated time (doc 03).

The engine drives the real core exactly as the Live Runtime will drive it in paper/live
(doc 03 §2); the two are peers (doc 01 §7 rule 11). It owns no strategy logic — it only
sequences the loop that binds a decision instant ``K`` to a simulated clock and threads
the point-in-time data, the strategy, and the broker together (doc 03 §6):

    for each session close K in the calendar:
        advance the simulated clock to K            (K becomes "now")
        settle any fills that have become feasible   (decide-on-close / fill-at-next-open)
        observe the market strictly as of K          (no-lookahead seam, doc 02 §7)
        ask the strategy for its intent              (pure function, doc 04 §5)
        size the intent into orders and route them   (Portfolio Engine placeholder, doc 05)

The engine reads no wall-clock and never branches on run mode: it is handed a
:class:`SimulatedClock` and simulated edges by the composition root, and that wiring —
not any internal flag — is what makes it a backtest (doc 01 §10).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from athena.data.market_data import MarketDataPort
from athena.domain.strategy import Intent, Observation, Strategy
from athena.execution.broker import Broker, Fill, Order, OrderSide
from athena.foundation.core.clock import SimulatedClock
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import Symbol


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """The outcome of a single deterministic backtest run."""

    fills: Sequence[Fill]


class BacktestingEngine:
    """Drives the core over a fixed calendar of session closes (doc 03 §6).

    Constructed entirely by the composition root from injected edges. ``strategy``
    is exposed as a public attribute so wiring can be verified — the same instance
    that was injected is the one driven — without reaching into internals.
    """

    def __init__(
        self,
        *,
        clock: SimulatedClock,
        calendar: Sequence[datetime],
        market_data: MarketDataPort,
        strategy: Strategy,
        broker: Broker,
        universe: Sequence[Symbol],
        base_quantity: int = 1,
    ) -> None:
        if base_quantity <= 0:
            raise ContractViolation("base_quantity must be positive")
        self._clock = clock
        self._calendar = tuple(calendar)
        self._market_data = market_data
        self.strategy = strategy
        self._broker = broker
        self._universe = tuple(universe)
        self._base_quantity = base_quantity

    def run(self) -> BacktestResult:
        fills: list[Fill] = []
        positions: dict[Symbol, int] = {}
        for k in self._calendar:
            self._clock.advance_to(k)
            for fill in self._broker.execute_pending(as_of=k):
                fills.append(fill)
                self._apply_fill(positions, fill)
            observation = self._observe(k)
            intent = self.strategy.evaluate(k, observation)
            self._route(k, intent, positions)
        return BacktestResult(fills=tuple(fills))

    def _observe(self, as_of: datetime) -> Observation:
        # Only what is knowable at K enters the observation — the anti-lookahead
        # seam. Everything the strategy sees flows through this one query.
        bars = {}
        for symbol in self._universe:
            bar = self._market_data.bar_as_of(symbol, as_of)
            if bar is not None:
                bars[symbol] = bar
        return Observation(as_of=as_of, bars=bars)

    def _route(self, as_of: datetime, intent: Intent, positions: dict[Symbol, int]) -> None:
        # PLACEHOLDER for the Portfolio Engine (doc 05). Real sizing converts
        # relative weights into orders against actual capital and lot sizes. Until
        # that engine exists, a trivial diff-to-target stub maps each unit of
        # target weight to ``base_quantity`` shares so the driver is exercisable
        # end-to-end. It relies on the decide-on-close / fill-at-next-open
        # invariant: a decision's fill settles before the next decision, so
        # ``positions`` is never stale when the next target is computed.
        for symbol in self._universe:
            target_weight = intent.target_weights.get(symbol, Decimal(0))
            target = int(target_weight * self._base_quantity)
            delta = target - positions.get(symbol, 0)
            if delta > 0:
                self._broker.submit(Order(symbol, OrderSide.BUY, delta), submitted_at=as_of)
            elif delta < 0:
                self._broker.submit(Order(symbol, OrderSide.SELL, -delta), submitted_at=as_of)

    @staticmethod
    def _apply_fill(positions: dict[Symbol, int], fill: Fill) -> None:
        signed = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
        positions[fill.symbol] = positions.get(fill.symbol, 0) + signed
