"""The Paper broker adapter — a faithful dress rehearsal, not a separate code path (doc 06 §5.3).

Paper trading is defined by doc 06 §5.3 as routing "against live/real-time data but
[committing] no real capital; architecturally the same path as backtest under a live
clock," and ADR-0005 fixes the consequence: **paper reuses the identical fill simulation
as the Simulated Broker** (doc 03 §7), differing only in what it is *wired to* — a
live/real-time market-data feed instead of a historical fixture — and *what drives it* —
a live clock (the Live Runtime) instead of the simulated calendar. That is the whole
point: parity between research and paper is guaranteed *by construction*, because the
fill/cost/slippage/position machinery is one implementation shared across both, not two
that must be kept in agreement.

Crucially, the paper fill convention is the **same decide-on-close / fill-at-next-open**
gap the Simulated Broker enforces (doc 03 §4.2). A daily-rebalance strategy decided at a
session close must, in paper, fill at the *next* session's opening print — never at the
close it was decided on — so paper carries the identical overnight execution gap as the
backtest. Filling instantly at the decision price would make paper *more optimistic* than
research and destroy the dress-rehearsal guarantee, so paper deliberately keeps the gap.

:class:`PaperBroker` is nonetheless a **distinct adapter type**, not a renamed Simulated
Broker, for three reasons: (1) it is wired to a live feed under a live clock, so the
composition root names the intent at the seam (paper is an adapter swap, not a code
branch, doc 06 §4.4); (2) it commits no real capital and must never be confused with the
live adapter at a wiring site; and (3) it is the designated home for paper-specific
evolution the backtest core should not carry — simulated venue latency, real-time feed-gap
handling, or a notional paper-cash account — none of which v1 needs. It delegates to the
shared simulation core so today it is thin *by design*: the thinness is the parity
guarantee made visible.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from algroww.data.market_data import MarketDataPort
from algroww.execution.broker import (
    BrokerCapabilities,
    Fill,
    Order,
    SimulatedBroker,
)
from algroww.execution.costs import CostModel, SlippageModel
from algroww.execution.primitives import Segment
from algroww.foundation.core.identifiers import Symbol


class PaperBroker:
    """Live-feed, no-real-capital adapter sharing the Simulated Broker's fill core (doc 06 §5.3).

    Constructed with a **live/real-time** :class:`MarketDataPort` (the same port shape the
    backtest fixture satisfies, now served by a real-time feed) and, optionally, the same
    pluggable, versioned slippage and cost models the Simulated Broker uses. It runs the
    identical fill simulation — decide-on-close / fill-at-next-open, position book as the
    source of truth (doc 06 §6), deterministic fill ordering — so a strategy promoted from
    research to paper trades through the *same* execution mechanics, exercised under a live
    clock by the Live Runtime rather than the simulated calendar.

    The delegation to an internal :class:`SimulatedBroker` core is intentional: it makes
    research↔paper parity a structural fact (one fill implementation, not two) rather than
    a property that must be re-verified. The versioned model accessors are forwarded so a
    paper run's record can capture exactly which cost and slippage models priced its fills,
    identically to a backtest (doc 03 §10, §13).
    """

    def __init__(
        self,
        live_data: MarketDataPort,
        *,
        slippage: SlippageModel | None = None,
        costs: CostModel | None = None,
        segment: Segment = Segment.DELIVERY,
    ) -> None:
        # The shared fill-simulation core (doc 06 §5.3 parity): identical mechanics to
        # backtest, pointed at a live/real-time feed instead of a historical fixture.
        self._sim = SimulatedBroker(
            live_data, slippage=slippage, costs=costs, segment=segment
        )

    @property
    def capabilities(self) -> BrokerCapabilities:
        """Paper offers exactly the minimal contract — no venue-specific rich order types."""
        return self._sim.capabilities

    @property
    def cost_model_version(self) -> str:
        """The wired cost model version, for the paper run record (doc 03 §10)."""
        return self._sim.cost_model_version

    @property
    def slippage_version(self) -> str:
        """The wired slippage model version, for the paper run record (doc 03 §13)."""
        return self._sim.slippage_version

    def submit(self, order: Order, submitted_at: datetime) -> None:
        self._sim.submit(order, submitted_at)

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]:
        return self._sim.execute_pending(as_of)

    def positions(self) -> Mapping[Symbol, int]:
        """The paper account's authoritative net position book (doc 06 §6)."""
        return self._sim.positions()

    def has_pending(self) -> bool:
        return self._sim.has_pending()

    def unfilled(self) -> Sequence[Order]:
        return self._sim.unfilled()
