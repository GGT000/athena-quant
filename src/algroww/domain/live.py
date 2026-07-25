"""The Live Runtime — the wall-clock peer of the Backtesting Engine (doc 01 §4.13).

Where the Backtesting Engine advances a *simulated* clock over a fixed calendar of
historical session closes, the Live Runtime advances *real* wall-clock time and drives the
identical Feature -> Strategy -> Portfolio -> Risk core on each rebalance instant, handing
approved targets to the same shared Execution Engine (doc 01 §4.13, §7 rule 11). The two
are pipeline *drivers*, not pipeline logic: neither reimplements the core, and neither
places orders itself. This symmetry is what makes research/production parity real — the
same core is exercised by both, so a strategy cannot behave differently live except through
the deliberately-injected edges (data source, clock, broker) (doc 01 §10).

**Tick, not loop.** The runtime exposes :meth:`tick` — one rebalance step — rather than
owning an infinite ``while True`` event loop. An external scheduler calls ``tick`` on the
configured cadence (daily at/after the close for a daily-rebalance strategy). Making the
step the unit keeps the runtime deterministic and unit-testable: a test drives it a fixed
number of ticks against a fake clock/broker and asserts the outcome, with no wall-clock
sleeping. The scheduling policy (when to tick) is a wiring concern above this class.

**Two differences from the backtest driver, both deliberate:**

- *No settlement invariant.* The backtest asserts every order routed at a prior decision
  has settled by the next one (decide-on-close / fill-at-next-open, guaranteed by ordered
  sessions). Live markets do not oblige: an order may remain pending or partially fill
  across ticks. The Live Runtime therefore does **not** assert an empty pending book; it
  relies on the Execution Engine diffing against the broker's *reported* positions, so a
  pending or partial order simply self-corrects on the next tick (doc 06 §4.2).
- *A live clock with a freshness guard.* Before every tick the runtime asserts the clock's
  time source is synchronised (doc 09 §4.3); a stale source is a fail-safe halt, never a
  silent proceed on untrustworthy time. A :meth:`preflight` check runs the same guard plus
  a broker-readiness probe once before a session begins, so a live adapter's pre-market
  OAuth token refresh failure (a :class:`BrokerAuthError`) halts the session before the
  first order rather than mid-flight (doc 06 §5.2).

Everything else — the anti-lookahead observation seam, the unbypassable Risk gate between
proposal and routing, marked-to-market equity accounting, and honest recording of
rejections — is the *same* shared machinery the backtest driver uses (``algroww.domain.driving``),
so the two drivers cannot drift apart. Single- and multi-strategy runtimes differ only in
the decision step, exactly as their backtest peers do.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from algroww.data.market_data import MarketDataPort
from algroww.domain.driving import (
    RejectedTarget,
    account_value,
    apply_fill,
    observe,
    settle_cash,
)
from algroww.domain.equity import EquityPoint
from algroww.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioEngine,
    TargetPortfolio,
)
from algroww.domain.risk import RiskEngine, RiskState
from algroww.domain.strategy import Observation, Strategy
from algroww.execution.broker import Broker, Fill
from algroww.execution.engine import ExecutionEngine, ExecutionReport
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import StrategyId, Symbol
from algroww.foundation.monitoring.core import AlertChannel


@runtime_checkable
class LiveClock(Protocol):
    """The clock shape the Live Runtime drives on (doc 09 §4.3).

    Beyond a source of the current time (``now``), a live clock can be *asked to prove*
    its time source is fresh (``assert_synced``): the runtime calls it before every tick,
    and a stale source raises rather than letting the runtime trade on untrustworthy time.
    Satisfied structurally by :class:`~algroww.foundation.core.clock.SystemClock` (whose
    ``assert_synced`` consults an injected sync monitor) and by test fakes, so which clock
    is behind it is a wiring choice, not a branch here.
    """

    def now(self) -> datetime: ...

    def assert_synced(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TickReport:
    """The honest outcome of one rebalance tick (doc 06 §4.5).

    Records exactly what the tick did: the ``fills`` settled at its start, a ``rejection``
    if the Risk gate refused the proposed target, and the ``execution`` report from routing
    (present only when a target was approved and routed). ``halted``/``halt_reason`` mirror
    the execution report's fail-safe halt (a tripped kill-switch or a broker failure) so a
    caller can react without unpacking it. A rejection is *not* a halt: it is normal control
    flow where risk declined the target, and no orders were placed.
    """

    as_of: datetime
    fills: Sequence[Fill] = ()
    rejection: RejectedTarget | None = None
    execution: ExecutionReport | None = None
    halted: bool = False
    halt_reason: str = ""


@dataclass
class _LiveState:
    """The mutable account state a live session carries across ticks."""

    cash: Decimal
    positions: dict[Symbol, int] = field(default_factory=dict)
    last_price: dict[Symbol, Decimal] = field(default_factory=dict)
    fills: list[Fill] = field(default_factory=list)
    rejections: list[RejectedTarget] = field(default_factory=list)
    equity_points: list[EquityPoint] = field(default_factory=list)


class _LiveDriver:
    """The shared live-driver machinery both runtimes inherit (doc 01 §4.13).

    Holds the injected edges, wraps the broker in the shared Execution Engine (so live
    routing obeys the kill-switch and reconciles against broker-reported truth exactly as
    the backtest does), and owns the tick sequence, the pre-flight guard, and the read
    accessors surveillance needs. The one thing it does *not* define is the decision step:
    each concrete runtime supplies :meth:`_decide`, the sole difference between the single-
    and multi-strategy drivers — mirroring how the backtest engines share one loop.
    """

    def __init__(
        self,
        *,
        clock: LiveClock,
        market_data: MarketDataPort,
        risk: RiskEngine,
        broker: Broker,
        universe: Sequence[Symbol],
        capital: Decimal,
        sectors: Mapping[Symbol, str] | None,
        alert_channel: AlertChannel | None,
    ) -> None:
        self._clock = clock
        self._market_data = market_data
        self._risk = risk
        self._universe = tuple(universe)
        self._capital = capital
        self._sectors = sectors
        # The same shared Execution Engine the backtest routes through (ADR-0005): it
        # obeys the Risk Engine's kill-switch independently of the gate (doc 06 §7) and
        # surfaces reconciliation discrepancies and halts on the alert channel if wired.
        self._execution = ExecutionEngine(
            broker, kill_switch=risk.kill_switch, alert_channel=alert_channel
        )
        self._state = _LiveState(cash=capital)

    # --- Session lifecycle -----------------------------------------------
    def preflight(self) -> None:
        """Assert the session is safe to begin, or fail loud (doc 06 §5.2, doc 09 §4.3).

        Run once before the first tick: the clock's time source must be fresh and the
        broker must be reachable and authenticated. Either failure raises — a fail-safe
        halt, never a silent proceed. A live adapter's pre-market OAuth token refresh
        failure surfaces here as a :class:`BrokerAuthError` (a broker error) from the
        readiness probe, so a stale/absent token halts the session before any order.
        """
        self._clock.assert_synced()
        # Reading positions exercises broker reachability and authentication; a
        # BrokerError (including auth/token failure) propagates as a fail-safe halt.
        self._execution.positions()

    def tick(self) -> TickReport:
        """Drive one rebalance step at the current wall-clock instant.

        Asserts clock freshness first (a stale source halts before any action), then runs
        the shared drive sequence: settle reported fills, observe strictly as of now,
        record the marked-to-market equity point, ask for a proposed target, pass it
        through the unbypassable Risk gate, and route an approved target through the shared
        Execution Engine. Unlike the backtest driver it asserts *no* settlement invariant:
        a pending or partial order self-corrects on the next tick via the target-vs-actual
        diff (doc 06 §4.2).
        """
        # Fail-safe pre-tick guard (doc 09 §4.3): never act on an unsynchronised clock.
        self._clock.assert_synced()
        as_of = self._clock.now()

        # 1. Settle the fills the broker reports as known by now, updating the local
        #    book, cash, and marks. In live these are venue-reported; in a fake, injected.
        tick_fills = list(self._execution.collect_fills(as_of=as_of))
        for fill in tick_fills:
            self._state.fills.append(fill)
            apply_fill(self._state.positions, fill)
            self._state.cash = settle_cash(self._state.cash, fill)
            self._state.last_price[fill.symbol] = fill.price

        # 2. Observe strictly as of now (anti-lookahead seam), refresh marks, and record
        #    the account-value point this tick — the timeline surveillance consumes.
        observation = observe(self._market_data, self._universe, as_of)
        prices = {symbol: bar.close for symbol, bar in observation.bars.items()}
        self._state.last_price.update(prices)
        marked = account_value(self._state.cash, self._state.positions, self._state.last_price)
        self._state.equity_points.append(EquityPoint(at=as_of, value=marked))

        # 3. Decide -> propose an absolute target (the only per-runtime difference).
        target = self._decide(as_of, observation, prices)

        # 4. RISK GATE (doc 05 §5) — independent and unbypassable, between proposal and
        #    routing. No path reaches the broker without passing this verdict.
        verdict = self._risk.evaluate(
            target, RiskState(prices=prices, capital=self._capital, sectors=self._sectors)
        )
        if not verdict.is_approved:
            rejection = RejectedTarget(as_of=as_of, verdict=verdict)
            self._state.rejections.append(rejection)
            return TickReport(as_of=as_of, fills=tuple(tick_fills), rejection=rejection)

        # 5. Route the approved target through the shared Execution Engine, which also
        #    obeys the kill-switch and fails safe on a broker error (doc 06 §4, §7).
        report = self._execution.route(target.quantities, as_of)
        return TickReport(
            as_of=as_of,
            fills=tuple(tick_fills),
            execution=report,
            halted=report.halted,
            halt_reason=report.halt_reason,
        )

    # --- The per-runtime decision seam -----------------------------------
    def _decide(
        self, as_of: datetime, observation: Observation, prices: Mapping[Symbol, Decimal]
    ) -> TargetPortfolio:
        raise NotImplementedError  # pragma: no cover - overridden by concrete runtimes

    # --- Read accessors surveillance and reconciliation need --------------
    @property
    def fills(self) -> Sequence[Fill]:
        """Every fill settled so far this session, in settlement order."""
        return tuple(self._state.fills)

    @property
    def rejections(self) -> Sequence[RejectedTarget]:
        """Every target the Risk gate refused so far this session."""
        return tuple(self._state.rejections)

    @property
    def equity_points(self) -> Sequence[EquityPoint]:
        """The marked-to-market account-value timeline, one point per tick (doc 11 §4)."""
        return tuple(self._state.equity_points)

    def positions(self) -> Mapping[Symbol, int]:
        """The broker's authoritative position book (doc 06 §6), the source of truth."""
        return self._execution.positions()


class LiveRuntime(_LiveDriver):
    """The single-strategy live driver — production peer of :class:`BacktestingEngine`.

    Constructed by the composition root from injected edges. ``strategy`` is exposed as a
    public attribute so wiring can be verified — the same instance injected is the one
    driven — without reaching into internals, exactly as the backtest engine does.
    ``sectors`` is optional reference data threaded into the risk state for a
    :class:`~algroww.domain.risk.SectorConcentrationRule`; ``alert_channel``, if wired,
    receives reconciliation discrepancies and fail-safe halts surfaced during routing.
    """

    def __init__(
        self,
        *,
        clock: LiveClock,
        market_data: MarketDataPort,
        strategy: Strategy,
        portfolio: PortfolioEngine,
        risk: RiskEngine,
        broker: Broker,
        universe: Sequence[Symbol],
        sectors: Mapping[Symbol, str] | None = None,
        alert_channel: AlertChannel | None = None,
    ) -> None:
        super().__init__(
            clock=clock,
            market_data=market_data,
            risk=risk,
            broker=broker,
            universe=universe,
            capital=portfolio.capital,
            sectors=sectors,
            alert_channel=alert_channel,
        )
        self.strategy = strategy
        self._portfolio = portfolio

    def _decide(
        self, as_of: datetime, observation: Observation, prices: Mapping[Symbol, Decimal]
    ) -> TargetPortfolio:
        intent = self.strategy.evaluate(as_of, observation)
        return self._portfolio.propose(intent, prices)


class MultiStrategyLiveRuntime(_LiveDriver):
    """The many-strategy live driver — production peer of :class:`MultiStrategyBacktestingEngine`.

    Each tick it asks *every* wired strategy for its intent as of now, hands the set to a
    :class:`MultiStrategyPortfolioEngine` that allocates capital across them and nets their
    targets into one book, and passes that single book through the same independent Risk
    gate before routing. Because it reuses the shared live-driver machinery, every
    protective property — anti-lookahead observation, unbypassable risk, kill-switch
    obedience, honest recording — holds identically to the single-strategy case; only the
    decision step differs. ``strategies`` is exposed so wiring can be verified.
    """

    def __init__(
        self,
        *,
        clock: LiveClock,
        market_data: MarketDataPort,
        strategies: Mapping[StrategyId, Strategy],
        portfolio: MultiStrategyPortfolioEngine,
        risk: RiskEngine,
        broker: Broker,
        universe: Sequence[Symbol],
        sectors: Mapping[Symbol, str] | None = None,
        alert_channel: AlertChannel | None = None,
    ) -> None:
        if not strategies:
            raise ContractViolation("a multi-strategy live session requires at least one strategy")
        super().__init__(
            clock=clock,
            market_data=market_data,
            risk=risk,
            broker=broker,
            universe=universe,
            capital=portfolio.capital,
            sectors=sectors,
            alert_channel=alert_channel,
        )
        self.strategies = dict(strategies)
        self._portfolio = portfolio

    def _decide(
        self, as_of: datetime, observation: Observation, prices: Mapping[Symbol, Decimal]
    ) -> TargetPortfolio:
        intents = {
            sid: strategy.evaluate(as_of, observation)
            for sid, strategy in self.strategies.items()
        }
        return self._portfolio.propose(intents, prices)
