"""The Portfolio Engine — turns relative intent into an absolute target (doc 05).

The strategy layer (doc 04) deliberately stops at *relative* intent: "favour these names,
at these relative weights", never a share count and never capital. This layer is where
that intent becomes concrete holdings against real money (doc 05 §1, §4.1). It *proposes*
a target portfolio; it never approves one — the independent Risk Engine disposes (doc 05
§5), and nothing reaches the broker without that verdict. This module builds only the
*proposal* half; the risk gate is a separate subsystem (the next slice).

Two decisions compose here (doc 05 §4.2): **capital allocation across strategies** and
**within-allocation construction**. The single-strategy :class:`PortfolioEngine` is the
degenerate case — all capital funds the one strategy. The
:class:`MultiStrategyPortfolioEngine` is the general case: it splits capital across
strategies via a pluggable :class:`~algroww.domain.allocation.CapitalAllocation`, constructs
each strategy's slice through the same :class:`PortfolioConstructor`, and **nets** the
per-strategy targets into one coherent book. Construction — mapping weights + capital +
as-of prices to integer share targets — is a pluggable :class:`PortfolioConstructor`,
exactly as doc 05 §4.2 requires.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import TYPE_CHECKING, Protocol

from algroww.domain.allocation import CapitalAllocation
from algroww.domain.strategy import Intent
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import StrategyId, Symbol

if TYPE_CHECKING:
    from algroww.domain.constraints import ConstructionConstraint


def _apply_constraints(
    target: TargetPortfolio,
    constraints: Sequence[ConstructionConstraint],
    prices: Mapping[Symbol, Decimal],
    capital: Decimal,
) -> TargetPortfolio:
    """Fold the construction constraints over a proposed target, in order.

    Each constraint may reshape the book or raise if it cannot be satisfied
    (doc 05 §4.3). Applied to the final book so a cap means the same thing whether
    one strategy or many produced it.
    """
    for constraint in constraints:
        target = constraint.apply(target, prices, capital)
    return target


@dataclass(frozen=True, slots=True)
class TargetPortfolio:
    """A *proposed* absolute target: desired whole-share holdings per instrument.

    Expressed in absolute shares against total capital (doc 05 §4.1), the output
    of construction and the input to the Risk gate. Only instruments with a
    non-zero target appear; a missing instrument means "hold none".
    """

    quantities: Mapping[Symbol, int]

    def __post_init__(self) -> None:
        for symbol, quantity in self.quantities.items():
            if quantity < 0:
                raise ContractViolation(f"target quantity for {symbol} must be non-negative")


class PortfolioConstructor(Protocol):
    """A pluggable construction method (doc 05 §4.2).

    Maps a strategy's relative intent, the capital allocated to it, and the prices
    knowable at the decision instant into a proposed :class:`TargetPortfolio`.
    Implementations must be deterministic and must use only as-of prices — no
    future information enters sizing (doc 05 §7).
    """

    def construct(
        self,
        intent: Intent,
        prices: Mapping[Symbol, Decimal],
        capital: Decimal,
    ) -> TargetPortfolio: ...


class WeightedConstructor:
    """Reference construction: size each name proportionally to its weight (doc 05 §4.2).

    Positive target weights are normalised to sum to one, each name is allocated
    that fraction of ``capital``, and the notional is converted to a whole number
    of shares (rounded *down* to a ``lot_size`` multiple, so a target never
    over-commits capital). Non-positive weights and names without an as-of price
    are skipped — the latter fails safe rather than sizing against a guessed price
    — and the *surviving* names are re-normalised to sum to one among themselves.
    An unpriced name therefore shrinks the effective universe: if intent is
    ``{A: 1, B: 1}`` but only A is priced, A receives 100% of capital, not 50%.
    Long-only by construction; short intent is a designed-for extension.
    """

    def __init__(self, *, lot_size: int = 1) -> None:
        if lot_size <= 0:
            raise ContractViolation("lot_size must be positive")
        self._lot_size = lot_size

    def construct(
        self,
        intent: Intent,
        prices: Mapping[Symbol, Decimal],
        capital: Decimal,
    ) -> TargetPortfolio:
        if capital < 0:
            raise ContractViolation("capital must be non-negative")
        positive = {
            symbol: weight
            for symbol, weight in intent.target_weights.items()
            if weight > 0 and symbol in prices
        }
        total_weight = sum(positive.values(), start=Decimal(0))
        quantities: dict[Symbol, int] = {}
        if total_weight <= 0:
            return TargetPortfolio(quantities=quantities)
        lot = Decimal(self._lot_size)
        for symbol, weight in positive.items():
            allocation = capital * weight / total_weight
            raw_lots = (allocation / prices[symbol] / lot).to_integral_value(rounding=ROUND_DOWN)
            shares = int(raw_lots) * self._lot_size
            if shares > 0:
                quantities[symbol] = shares
        return TargetPortfolio(quantities=quantities)


class PortfolioEngine:
    """Proposes a target portfolio from a single strategy's intent (doc 05 §4).

    Holds the total capital and a pluggable construction method. It *proposes*
    only — the target it returns is unapproved until the Risk Engine validates it
    (doc 05 §4.5). This is the degenerate, single-strategy case of allocation: the
    full capital funds the one strategy. Running several strategies at once — where
    *how much each gets* becomes a research question — is the
    :class:`MultiStrategyPortfolioEngine`.
    """

    def __init__(
        self,
        *,
        capital: Decimal,
        constructor: PortfolioConstructor,
        constraints: Sequence[ConstructionConstraint] = (),
    ) -> None:
        if capital < 0:
            raise ContractViolation("capital must be non-negative")
        self._capital = capital
        self._constructor = constructor
        self._constraints = tuple(constraints)

    @property
    def capital(self) -> Decimal:
        """The total capital the book is sized against (for the risk state / record)."""
        return self._capital

    def propose(self, intent: Intent, prices: Mapping[Symbol, Decimal]) -> TargetPortfolio:
        target = self._constructor.construct(intent, prices, self._capital)
        return _apply_constraints(target, self._constraints, prices, self._capital)


class MultiStrategyPortfolioEngine:
    """Proposes one target book from many strategies' intents (doc 05 §4.2).

    This is where "many concurrent strategies" becomes a single, coherent
    proposal. It composes the two portfolio decisions explicitly:

    1. **Allocation** — a pluggable :class:`~algroww.domain.allocation.CapitalAllocation`
       divides the total capital across the strategies that produced intent this
       decision. *How much* each strategy commands is a hypothesis, not a constant.
    2. **Construction** — each strategy's slice of capital is sized into a
       :class:`TargetPortfolio` by the same pluggable :class:`PortfolioConstructor`
       used in the single-strategy case, so the sizing logic is shared, not forked.

    The per-strategy targets are then **netted**: quantities for the same instrument
    are summed into one book, so two strategies that both want an instrument express
    a single combined position rather than two competing orders (doc 05 §4.2). v1 is
    long-only, so netting is summation; opposing (long/short) netting is the
    designed-for extension. Netting is order-independent — strategies are combined in
    sorted-id order purely for deterministic construction, and addition commutes — so
    the proposed book is identical regardless of strategy iteration order.

    Like :class:`PortfolioEngine`, it *proposes* only: the netted book is unapproved
    until the independent Risk Engine validates it (doc 05 §5). It never nets away a
    risk concern — netting is a construction step, and the gate still sees the final
    book.
    """

    def __init__(
        self,
        *,
        capital: Decimal,
        allocation: CapitalAllocation,
        constructor: PortfolioConstructor,
        constraints: Sequence[ConstructionConstraint] = (),
    ) -> None:
        if capital < 0:
            raise ContractViolation("capital must be non-negative")
        self._capital = capital
        self._allocation = allocation
        self._constructor = constructor
        self._constraints = tuple(constraints)

    @property
    def capital(self) -> Decimal:
        """The total capital the book is sized against (for the risk state / record)."""
        return self._capital

    @property
    def allocation_version(self) -> str:
        """The wired allocation policy's version, for the run record (doc 03 §10)."""
        return self._allocation.version

    def propose(
        self,
        intents: Mapping[StrategyId, Intent],
        prices: Mapping[Symbol, Decimal],
    ) -> TargetPortfolio:
        strategy_ids = sorted(intents, key=lambda sid: sid.value)
        allocations = self._allocation.allocate(strategy_ids, self._capital)
        netted: dict[Symbol, int] = {}
        for sid in strategy_ids:
            # A strategy present in the active set but absent from the split cannot
            # occur: allocation returns a share for every id it was handed. Guard it
            # anyway so a future allocation policy that dropped a strategy would fail
            # loud here rather than silently under-fund it.
            slice_capital = allocations.get(sid)
            if slice_capital is None:
                raise ContractViolation(
                    f"allocation returned no capital for active strategy {sid}"
                )
            target = self._constructor.construct(intents[sid], prices, slice_capital)
            for symbol, quantity in target.quantities.items():
                netted[symbol] = netted.get(symbol, 0) + quantity
        # Constraints apply to the final, netted book (doc 05 §4.3): a cap means the
        # same thing whether one strategy or ten produced the target.
        return _apply_constraints(
            TargetPortfolio(quantities=netted), self._constraints, prices, self._capital
        )
