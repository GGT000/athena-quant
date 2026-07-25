"""Construction constraints — shaping the *proposal*, not gating it (doc 05 §4.3).

A construction constraint is a rule the Portfolio Engine applies to a *proposed* target
before it leaves the engine: an investable-universe restriction, a diversification cap on
the number of holdings, a per-position size ceiling. These are deliberately **distinct from
risk limits** (doc 05 §4.3, §5): a risk limit is an independent, unbypassable gate that
*rejects* a target it deems unsafe (doc 05 §5.4); a construction constraint is part of *how
the portfolio is built* — it shapes the proposal the engine emits, or refuses to emit one at
all when the constraint cannot be honoured. The same numeric idea (e.g. a per-position size
limit) can legitimately appear on both sides: construction may proactively *size within* a
ceiling, while risk independently *rejects* anything above one. Keeping the two concepts in
separate subsystems is what prevents a construction preference from being mistaken for a
safety guarantee.

Two postures, matching doc 05 §9 ("fail loud in research"):

- **Shape** — a constraint may return a modified target (e.g. a position sized down to fit a
  ceiling). Shaping never *invents* exposure; it only reduces.
- **Halt** — when a constraint cannot be satisfied and there is no deterministic, defensible
  way to satisfy it (an instrument outside the investable universe; more names than a
  holdings cap allows, with no ranking to choose which to drop; a position that cannot be
  valued), it raises rather than silently dropping or guessing. In research, an infeasible
  construction is a result to confront, not to paper over.

Constraints are pluggable (:class:`ConstructionConstraint`) and compose in order; the
Portfolio Engine applies them to the final (post-netting) book, so a cap means the same
thing whether one strategy or ten produced the target.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from decimal import ROUND_DOWN, Decimal
from typing import Protocol

from algroww.domain.portfolio import TargetPortfolio
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol


class ConstructionConstraint(Protocol):
    """A pluggable rule applied to a proposed target during construction (doc 05 §4.3).

    Given the proposed target, the as-of prices, and the total capital, returns a
    (possibly reshaped) target, or raises :class:`ContractViolation` if the
    constraint cannot be satisfied. Implementations must be deterministic and must
    never *increase* exposure — a constraint only ever tightens a proposal.
    """

    def apply(
        self,
        target: TargetPortfolio,
        prices: Mapping[Symbol, Decimal],
        capital: Decimal,
    ) -> TargetPortfolio: ...


class InvestableUniverse:
    """Restrict the book to an allowed set of instruments (doc 05 §4.3).

    A target that names any instrument outside the allowed set is a
    misconfiguration — a strategy reaching for something the portfolio is not
    permitted to hold — so it *halts loudly* rather than silently dropping the
    offending name and proceeding with a quietly different book. An empty allowed
    set is rejected at construction: "no instrument is investable" is never a
    coherent portfolio configuration.
    """

    def __init__(self, allowed: Collection[Symbol]) -> None:
        allowed_set = frozenset(allowed)
        if not allowed_set:
            raise ContractViolation("investable universe must contain at least one symbol")
        self._allowed = allowed_set

    def apply(
        self,
        target: TargetPortfolio,
        prices: Mapping[Symbol, Decimal],
        capital: Decimal,
    ) -> TargetPortfolio:
        outside = sorted(
            symbol.value for symbol in target.quantities if symbol not in self._allowed
        )
        if outside:
            raise ContractViolation(
                f"target names instruments outside the investable universe: {outside}"
            )
        return target


class MaxHoldings:
    """Cap the number of distinct positions in the book (doc 05 §4.3).

    A diversification/operational ceiling. When a target holds more names than the
    cap allows it *halts loudly*: there is no defensible, deterministic way to
    decide which positions to drop without a preference ranking the constraint does
    not have, so the infeasibility is surfaced for the researcher to resolve rather
    than resolved by an arbitrary rule.
    """

    def __init__(self, max_positions: int) -> None:
        if max_positions <= 0:
            raise ContractViolation("max_positions must be positive")
        self._max_positions = max_positions

    def apply(
        self,
        target: TargetPortfolio,
        prices: Mapping[Symbol, Decimal],
        capital: Decimal,
    ) -> TargetPortfolio:
        held = len(target.quantities)
        if held > self._max_positions:
            raise ContractViolation(
                f"target holds {held} positions, exceeding the cap of "
                f"{self._max_positions}; no ranking exists to choose which to drop"
            )
        return target


class PositionValueCap:
    """Size every position down to a per-name notional ceiling (doc 05 §4.3).

    A *shaping* constraint: for each holding it computes the largest whole-lot share
    count whose notional does not exceed ``max_value`` and reduces the position to it
    (a position already under the ceiling is untouched; one sized to zero drops out).
    It only ever reduces exposure. A holding that cannot be valued — the targeted
    instrument has no as-of price — *halts loudly*, because a size ceiling cannot be
    honoured against an unknown price.

    This is deliberately the construction-side twin of
    :class:`~algroww.domain.risk.MaxPositionValueRule`: construction sizes *within* the
    ceiling proactively; risk independently *rejects* anything above one. The two are
    separate subsystems on purpose (doc 05 §4.3).
    """

    def __init__(self, *, max_value: Decimal, lot_size: int = 1) -> None:
        if max_value <= 0:
            raise ContractViolation("max_value must be positive")
        if lot_size <= 0:
            raise ContractViolation("lot_size must be positive")
        self._max_value = max_value
        self._lot_size = lot_size

    def apply(
        self,
        target: TargetPortfolio,
        prices: Mapping[Symbol, Decimal],
        capital: Decimal,
    ) -> TargetPortfolio:
        lot = Decimal(self._lot_size)
        capped: dict[Symbol, int] = {}
        for symbol, quantity in target.quantities.items():
            price = prices.get(symbol)
            if price is None:
                raise ContractViolation(
                    f"cannot cap {symbol}: no as-of price to value the position"
                )
            if price * quantity <= self._max_value:
                capped[symbol] = quantity
                continue
            max_lots = (self._max_value / price / lot).to_integral_value(rounding=ROUND_DOWN)
            shares = int(max_lots) * self._lot_size
            if shares > 0:
                capped[symbol] = shares
        return TargetPortfolio(quantities=capped)
