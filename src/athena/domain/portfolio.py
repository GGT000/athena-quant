"""The Portfolio Engine — turns relative intent into an absolute target (doc 05).

The strategy layer (doc 04) deliberately stops at *relative* intent: "favour these names,
at these relative weights", never a share count and never capital. This layer is where
that intent becomes concrete holdings against real money (doc 05 §1, §4.1). It *proposes*
a target portfolio; it never approves one — the independent Risk Engine disposes (doc 05
§5), and nothing reaches the broker without that verdict. This module builds only the
*proposal* half; the risk gate is a separate subsystem (the next slice).

Two decisions compose here (doc 05 §4.2): **capital allocation across strategies** and
**within-allocation construction**. This slice drives a single strategy, so allocation is
trivially "all capital to the one strategy"; the allocation contract that makes
*how much each strategy gets* a testable hypothesis is the natural multi-strategy
extension. Construction — mapping weights + capital + as-of prices to integer share
targets — is a pluggable :class:`PortfolioConstructor`, exactly as doc 05 §4.2 requires.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import Protocol

from athena.domain.strategy import Intent
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import Symbol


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
    """Proposes a target portfolio from strategy intent (doc 05 §4).

    Holds the total capital and a pluggable construction method. It *proposes*
    only — the target it returns is unapproved until the Risk Engine validates it
    (doc 05 §4.5). Single-strategy for now: the full capital funds the one
    strategy, and the capital-allocation-across-strategies contract (doc 05 §4.2)
    is the multi-strategy extension seam.
    """

    def __init__(self, *, capital: Decimal, constructor: PortfolioConstructor) -> None:
        if capital < 0:
            raise ContractViolation("capital must be non-negative")
        self._capital = capital
        self._constructor = constructor

    def propose(self, intent: Intent, prices: Mapping[Symbol, Decimal]) -> TargetPortfolio:
        return self._constructor.construct(intent, prices, self._capital)
