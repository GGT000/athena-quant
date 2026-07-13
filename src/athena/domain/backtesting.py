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
        propose an absolute target from that intent  (Portfolio Engine, doc 05)
        validate the target — approve or reject      (independent Risk gate, doc 05 §5)
        diff approved target vs holdings, route it   (decide-on-close / fill-at-next-open)

The engine reads no wall-clock and never branches on run mode: it is handed a
:class:`SimulatedClock` and simulated edges by the composition root, and that wiring —
not any internal flag — is what makes it a backtest (doc 01 §10).

Sizing is no longer the engine's concern: it delegates to the injected Portfolio Engine
(doc 05), which *proposes* an absolute target from the strategy's relative intent. The
independent Risk Engine then approves or rejects that target (doc 05 §5); only an approved
target is diffed against holdings and routed. No path reaches the broker without a verdict.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from athena.data.market_data import MarketDataPort
from athena.domain.portfolio import PortfolioEngine, TargetPortfolio
from athena.domain.risk import RiskEngine, RiskState, RiskVerdict
from athena.domain.strategy import Observation, Strategy
from athena.execution.broker import Broker, Fill, Order, OrderSide
from athena.foundation.core.clock import SimulatedClock
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import Symbol


@dataclass(frozen=True, slots=True)
class RejectedTarget:
    """A target the Risk Engine refused, recorded as first-class control flow (doc 05 §5.4)."""

    as_of: datetime
    verdict: RiskVerdict


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """The outcome of a single deterministic backtest run.

    Records every outcome honestly (doc 05 §7): the ``fills`` that occurred, the
    ``rejections`` where the Risk Engine refused a proposed target (a risk
    rejection is data, not an error), and the ``unfilled_orders`` that were routed
    but never filled before the calendar ended — an order submitted after the last
    session has no next-open to fill against, and that is an explicit result, not a
    silently discarded intent.
    """

    fills: Sequence[Fill]
    rejections: Sequence[RejectedTarget] = ()
    unfilled_orders: Sequence[Order] = ()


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
        portfolio: PortfolioEngine,
        risk: RiskEngine,
        broker: Broker,
        universe: Sequence[Symbol],
    ) -> None:
        self._clock = clock
        self._calendar = tuple(calendar)
        self._market_data = market_data
        self.strategy = strategy
        self._portfolio = portfolio
        self._risk = risk
        self._broker = broker
        self._universe = tuple(universe)

    def run(self) -> BacktestResult:
        fills: list[Fill] = []
        rejections: list[RejectedTarget] = []
        positions: dict[Symbol, int] = {}
        for k in self._calendar:
            self._clock.advance_to(k)
            for fill in self._broker.execute_pending(as_of=k):
                fills.append(fill)
                self._apply_fill(positions, fill)
            # Settlement invariant (doc 03 §4.2): under decide-on-close /
            # fill-at-next-open, every order routed at a prior decision instant has
            # a next-open strictly before this close, so it has just settled above.
            # Assert it rather than trust it: a future fill convention that left an
            # order pending across two decisions would make ``positions`` stale and
            # ``_route`` emit a duplicate order (an accidental 2x position).
            if self._broker.has_pending():
                raise ContractViolation(
                    "broker has unsettled orders at a decision instant; the "
                    "decide-on-close / fill-at-next-open invariant is violated"
                )
            observation = self._observe(k)
            intent = self.strategy.evaluate(k, observation)
            prices = {symbol: bar.close for symbol, bar in observation.bars.items()}
            target = self._portfolio.propose(intent, prices)
            # RISK GATE (doc 05 §5) — the independent, unbypassable verdict sits
            # here, between proposal and routing. There is *no* code path from a
            # proposed target to the broker that does not pass through this verdict.
            verdict = self._risk.evaluate(target, RiskState(prices=prices))
            if verdict.is_approved:
                self._route(k, target, positions)
            else:
                # Rejection is normal control flow: the target is not taken, and
                # the refusal is recorded (doc 05 §5.4).
                rejections.append(RejectedTarget(as_of=k, verdict=verdict))
        # Orders routed at the final close have no next-open to fill against; they
        # are surfaced, not silently dropped.
        return BacktestResult(
            fills=tuple(fills),
            rejections=tuple(rejections),
            unfilled_orders=tuple(self._broker.unfilled()),
        )

    def _observe(self, as_of: datetime) -> Observation:
        # Only what is knowable at K enters the observation — the anti-lookahead
        # seam. Everything the strategy sees flows through this one query.
        bars = {}
        for symbol in self._universe:
            bar = self._market_data.bar_as_of(symbol, as_of)
            if bar is not None:
                bars[symbol] = bar
        return Observation(as_of=as_of, bars=bars)

    def _route(
        self, as_of: datetime, target: TargetPortfolio, positions: Mapping[Symbol, int]
    ) -> None:
        # Diff the proposed target against current holdings into orders. Iterating a
        # sorted union of held and targeted symbols keeps order generation
        # deterministic. ``positions`` is never stale here: the settlement invariant
        # is asserted at the top of each decision step in ``run`` (no order may be
        # pending when the next target is computed), so a prior decision's fill has
        # always settled into ``positions`` before this diff runs.
        symbols = sorted(
            set(target.quantities) | set(positions), key=lambda symbol: symbol.value
        )
        for symbol in symbols:
            delta = target.quantities.get(symbol, 0) - positions.get(symbol, 0)
            if delta > 0:
                self._broker.submit(Order(symbol, OrderSide.BUY, delta), submitted_at=as_of)
            elif delta < 0:
                self._broker.submit(Order(symbol, OrderSide.SELL, -delta), submitted_at=as_of)

    @staticmethod
    def _apply_fill(positions: dict[Symbol, int], fill: Fill) -> None:
        signed = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
        positions[fill.symbol] = positions.get(fill.symbol, 0) + signed
