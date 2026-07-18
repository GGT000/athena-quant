"""The Backtesting Engine — the research-mode *driver* over simulated time (doc 03).

The engine drives the real core exactly as the Live Runtime will drive it in paper/live
(doc 03 §2); the two are peers (doc 01 §7 rule 11). It owns no strategy logic — it only
sequences the loop that binds a decision instant ``K`` to a simulated clock and threads
the point-in-time data, the strategy (or strategies), the Portfolio Engine, the Risk gate,
and the shared Execution Engine together (doc 03 §6; doc 06 §4):

    for each session close K in the calendar:
        advance the simulated clock to K            (K becomes "now")
        settle any fills that have become feasible   (decide-on-close / fill-at-next-open)
        observe the market strictly as of K          (no-lookahead seam, doc 02 §7)
        ask the strategy/strategies for intent       (pure functions, doc 04 §5)
        propose an absolute target from that intent  (Portfolio Engine, doc 05)
        validate the target — approve or reject      (independent Risk gate, doc 05 §5)
        hand the approved target to the Execution Engine (target-vs-actual diff, doc 06 §4)

The engine reads no wall-clock and never branches on run mode: it is handed a
:class:`SimulatedClock` and simulated edges by the composition root, and that wiring —
not any internal flag — is what makes it a backtest (doc 01 §10).

Sizing is not the engine's concern: it delegates to the injected Portfolio Engine
(doc 05), which *proposes* an absolute target. The independent Risk Engine then approves or
rejects that target (doc 05 §5); only an approved target is handed to the Execution Engine,
which diffs it against the broker's reported holdings and routes the difference. No path
reaches the broker without a verdict, and routing is the *same* Execution Engine the Live
Runtime uses, so the live execution path is exercised from the first backtest (ADR-0005).

Two drivers share this loop verbatim so their guarantees are one implementation, not two:
:class:`BacktestingEngine` drives a single strategy through a :class:`PortfolioEngine`, and
:class:`MultiStrategyBacktestingEngine` drives many strategies through a
:class:`MultiStrategyPortfolioEngine` that allocates capital across them and nets their
targets. The only difference between them is the *decision* step — how intent becomes a
proposed target — captured in a small callable; the settlement, no-lookahead observation,
risk gate, and routing are the identical shared loop.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from athena.data.market_data import MarketDataPort
from athena.domain.equity import EquityPoint
from athena.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioEngine,
    TargetPortfolio,
)
from athena.domain.risk import RiskEngine, RiskState, RiskVerdict
from athena.domain.strategy import Observation, Strategy
from athena.execution.broker import Broker, Fill, Order, OrderSide
from athena.execution.engine import ExecutionEngine
from athena.foundation.core.clock import SimulatedClock
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import StrategyId, Symbol

# How intent becomes a proposed target: the one step that differs between the
# single- and multi-strategy drivers. Everything else in the loop is shared.
_Decide = Callable[[datetime, Observation, Mapping[Symbol, Decimal]], TargetPortfolio]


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

    ``equity_points`` is the run's marked-to-market account-value timeline (doc 11
    §4): one :class:`~athena.domain.equity.EquityPoint` per decision instant ``K``,
    recording cash plus positions marked at the prices observed as of ``K``. It is
    the substrate the Analytics subsystem (doc 11) and the Experiment Ledger (doc 07)
    consume; emitting it here lets any engine run be handed straight to analysis or
    surveillance without a separate marking pass. Positions are marked at the last
    price observed at or before ``K`` (carry-forward, never a future price), so the
    curve carries no lookahead.
    """

    fills: Sequence[Fill]
    rejections: Sequence[RejectedTarget] = ()
    unfilled_orders: Sequence[Order] = ()
    equity_points: Sequence[EquityPoint] = ()


def _observe(
    market_data: MarketDataPort, universe: Sequence[Symbol], as_of: datetime
) -> Observation:
    # Only what is knowable at K enters the observation — the anti-lookahead seam.
    # Everything a strategy sees flows through this one point-in-time query.
    bars = {}
    for symbol in universe:
        bar = market_data.bar_as_of(symbol, as_of)
        if bar is not None:
            bars[symbol] = bar
    return Observation(as_of=as_of, bars=bars)


def _apply_fill(positions: dict[Symbol, int], fill: Fill) -> None:
    signed = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
    positions[fill.symbol] = positions.get(fill.symbol, 0) + signed


def _settle_cash(cash: Decimal, fill: Fill) -> Decimal:
    # Cash moves by the traded notional net of the fill's statutory charges: a BUY
    # spends notional plus charges, a SELL receives notional less charges (doc 03 §8).
    # Charges always leave the account regardless of side.
    notional = fill.price * fill.quantity
    if fill.side is OrderSide.BUY:
        return cash - notional - fill.charges.total
    return cash + notional - fill.charges.total


def _account_value(
    cash: Decimal, positions: Mapping[Symbol, int], last_price: Mapping[Symbol, Decimal]
) -> Decimal:
    # Total account value = cash + positions marked at their last observed price. A
    # held symbol always has a price: it was priced when its fill settled (seeded from
    # the fill) and refreshed at every close it is observed. Flat positions contribute
    # nothing and are skipped.
    value = cash
    for symbol, quantity in positions.items():
        if quantity == 0:
            continue
        price = last_price.get(symbol)
        if price is not None:
            value += price * quantity
    return value


def _route(
    execution: ExecutionEngine,
    as_of: datetime,
    target: TargetPortfolio,
) -> None:
    # Routing is delegated to the shared Execution Engine (doc 06 §4; ADR-0005): it
    # diffs the approved target against the broker's *reported* actual positions (the
    # source of truth, doc 06 §6), reconciles intended vs. actual, obeys the kill-
    # switch, and fails safe on a broker error. In backtest the Simulated Broker's
    # reported state is deterministic, so reconciliation is trivially exact and the
    # identical execution path that will place live orders is exercised here. Only the
    # broker-neutral quantities cross the seam, so the execution ring stays domain-free.
    execution.route(target.quantities, as_of)


def _drive(
    *,
    clock: SimulatedClock,
    calendar: Sequence[datetime],
    market_data: MarketDataPort,
    universe: Sequence[Symbol],
    execution: ExecutionEngine,
    risk: RiskEngine,
    capital: Decimal,
    sectors: Mapping[Symbol, str] | None,
    decide: _Decide,
) -> BacktestResult:
    """The shared driver loop (doc 03 §6). Both engines run this exact sequence.

    ``decide`` is the only pluggable step — it turns the point-in-time observation
    into a proposed target. Everything protective (settlement invariant, anti-
    lookahead observation, the risk gate, deterministic routing, and honest
    recording of rejections and unfilled orders) is implemented once, here, so the
    single- and multi-strategy drivers cannot drift apart.

    Routing goes through the injected :class:`~athena.execution.engine.ExecutionEngine`
    (ADR-0005), so the backtest exercises the *same* execution path — target-vs-actual
    diff, reconciliation, kill-switch obedience, fail-safe — that the Live Runtime uses.
    """
    fills: list[Fill] = []
    rejections: list[RejectedTarget] = []
    positions: dict[Symbol, int] = {}
    cash = capital
    last_price: dict[Symbol, Decimal] = {}
    equity_points: list[EquityPoint] = []
    for k in calendar:
        clock.advance_to(k)
        for fill in execution.collect_fills(as_of=k):
            fills.append(fill)
            _apply_fill(positions, fill)
            cash = _settle_cash(cash, fill)
            # Seed a mark for the traded symbol from the fill price, so a position is
            # never unpriced even before its first post-settlement observation.
            last_price[fill.symbol] = fill.price
        # Settlement invariant (doc 03 §4.2): under decide-on-close / fill-at-next-
        # open, every order routed at a prior decision instant has a next-open
        # strictly before this close, so it has just settled above. Assert it rather
        # than trust it: a future fill convention that left an order pending across
        # two decisions would make ``positions`` stale and ``_route`` emit a
        # duplicate order (an accidental 2x position).
        if execution.has_pending():
            raise ContractViolation(
                "broker has unsettled orders at a decision instant; the "
                "decide-on-close / fill-at-next-open invariant is violated"
            )
        observation = _observe(market_data, universe, k)
        prices = {symbol: bar.close for symbol, bar in observation.bars.items()}
        # Refresh marks with everything observable as of K (never a future price),
        # then record the account-value point for this instant (doc 11 §4).
        last_price.update(prices)
        equity_points.append(EquityPoint(at=k, value=_account_value(cash, positions, last_price)))
        target = decide(k, observation, prices)
        # RISK GATE (doc 05 §5) — the independent, unbypassable verdict sits here,
        # between proposal and routing. There is *no* code path from a proposed
        # target to the broker that does not pass through this verdict, in either
        # the single- or multi-strategy driver.
        verdict = risk.evaluate(
            target, RiskState(prices=prices, capital=capital, sectors=sectors)
        )
        if verdict.is_approved:
            _route(execution, k, target)
        else:
            # Rejection is normal control flow: the target is not taken, and the
            # refusal is recorded (doc 05 §5.4).
            rejections.append(RejectedTarget(as_of=k, verdict=verdict))
    # Orders routed at the final close have no next-open to fill against; they are
    # surfaced, not silently dropped.
    return BacktestResult(
        fills=tuple(fills),
        rejections=tuple(rejections),
        unfilled_orders=tuple(execution.unfilled()),
        equity_points=tuple(equity_points),
    )


class BacktestingEngine:
    """Drives the core over a fixed calendar of session closes (doc 03 §6).

    Constructed entirely by the composition root from injected edges. ``strategy``
    is exposed as a public attribute so wiring can be verified — the same instance
    that was injected is the one driven — without reaching into internals. This is
    the single-strategy driver; :class:`MultiStrategyBacktestingEngine` is its
    many-strategy peer and shares the identical loop.

    ``sectors`` is optional reference data (instrument -> sector) threaded into the
    risk state so a :class:`~athena.domain.risk.SectorConcentrationRule`, if wired,
    can evaluate — the single-strategy engine is otherwise sector-blind and every
    target that rule guards would fail safe. It is ``None`` when no sector-aware
    rule is in play, exactly as in the multi-strategy peer.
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
        sectors: Mapping[Symbol, str] | None = None,
    ) -> None:
        self._clock = clock
        self._calendar = tuple(calendar)
        self._market_data = market_data
        self.strategy = strategy
        self._portfolio = portfolio
        self._risk = risk
        self._broker = broker
        self._universe = tuple(universe)
        self._sectors = sectors

    def run(self) -> BacktestResult:
        def decide(
            as_of: datetime, observation: Observation, prices: Mapping[Symbol, Decimal]
        ) -> TargetPortfolio:
            intent = self.strategy.evaluate(as_of, observation)
            return self._portfolio.propose(intent, prices)

        # Wrap the injected broker in the shared Execution Engine, obeying the Risk
        # Engine's kill-switch independently of the gate (doc 06 §7; ADR-0005).
        execution = ExecutionEngine(self._broker, kill_switch=self._risk.kill_switch)
        return _drive(
            clock=self._clock,
            calendar=self._calendar,
            market_data=self._market_data,
            universe=self._universe,
            execution=execution,
            risk=self._risk,
            capital=self._portfolio.capital,
            sectors=self._sectors,
            decide=decide,
        )


class MultiStrategyBacktestingEngine:
    """Drives many concurrent strategies through one portfolio and one risk gate.

    The many-strategy peer of :class:`BacktestingEngine` (doc 05 §2, §4.2). Each
    session close it asks *every* strategy for its intent as-of ``K``, hands the set
    to a :class:`MultiStrategyPortfolioEngine` that allocates capital across them and
    nets their targets into one book, and passes that single book through the same
    independent Risk gate before routing. Because it reuses the shared driver loop,
    every protective invariant — no-lookahead, settlement, unbypassable risk,
    honest recording — holds identically to the single-strategy case; only the
    decision step differs.

    ``strategies`` is exposed so wiring can be verified. ``sectors`` is optional
    reference data (instrument -> sector) threaded into the risk state so a
    :class:`~athena.domain.risk.SectorConcentrationRule`, if wired, can evaluate; it
    is ``None`` when no sector-aware rule is in play.

    ``sectors`` is a *static* mapping in v1 — the classification of an instrument is
    assumed constant across the run. Real sector membership drifts over time (index
    reconstitution, sector reclassification), so the designed-for extension is to
    resolve the sector map *point-in-time as of* ``K`` through the Data Engine — the
    same survivorship-free, as-of discipline the universe and prices already obey
    (doc 02 §7). The port shape (a plain ``Mapping[Symbol, str]``) is the v1
    simplification of that as-of resolution, not a statement that sectors are fixed.
    """

    def __init__(
        self,
        *,
        clock: SimulatedClock,
        calendar: Sequence[datetime],
        market_data: MarketDataPort,
        strategies: Mapping[StrategyId, Strategy],
        portfolio: MultiStrategyPortfolioEngine,
        risk: RiskEngine,
        broker: Broker,
        universe: Sequence[Symbol],
        sectors: Mapping[Symbol, str] | None = None,
    ) -> None:
        if not strategies:
            raise ContractViolation("a multi-strategy run requires at least one strategy")
        self._clock = clock
        self._calendar = tuple(calendar)
        self._market_data = market_data
        self.strategies = dict(strategies)
        self._portfolio = portfolio
        self._risk = risk
        self._broker = broker
        self._universe = tuple(universe)
        self._sectors = sectors

    def run(self) -> BacktestResult:
        def decide(
            as_of: datetime, observation: Observation, prices: Mapping[Symbol, Decimal]
        ) -> TargetPortfolio:
            intents = {
                sid: strategy.evaluate(as_of, observation)
                for sid, strategy in self.strategies.items()
            }
            return self._portfolio.propose(intents, prices)

        execution = ExecutionEngine(self._broker, kill_switch=self._risk.kill_switch)
        return _drive(
            clock=self._clock,
            calendar=self._calendar,
            market_data=self._market_data,
            universe=self._universe,
            execution=execution,
            risk=self._risk,
            capital=self._portfolio.capital,
            sectors=self._sectors,
            decide=decide,
        )
