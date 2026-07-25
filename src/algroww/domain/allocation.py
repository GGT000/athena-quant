"""Capital allocation across strategies (doc 05 §4.2) — the first-class question.

Algroww is multi-strategy by construction (doc 00): the moment more than one hypothesis
runs at once, *how much capital each strategy commands* stops being a constant and becomes
a research question in its own right. This module makes that question a **pluggable,
versioned contract**, exactly as the cost and slippage models are (doc 03 §8): the split is
a hypothesis to be compared and recorded, not a hardcoded assumption.

The contract is deliberately narrow. Allocation divides a total capital budget across a set
of strategy identities and returns *how much money each one may deploy* — nothing else. It
does not construct positions (that is the :class:`~algroww.domain.portfolio.PortfolioConstructor`),
does not net across strategies (that is the Portfolio Engine), and does not validate risk
(that is the Risk Engine, doc 05 §5). Keeping allocation on its own side of that line is what
lets an equal-weight split be swapped for a volatility-parity or performance-weighted one
without touching a single line of construction, netting, or risk code (doc 05 §8).

Two structural postures:

- **The split is exact.** The per-strategy allocations sum to *exactly* the total capital
  (to the paisa), never a rounded approximation that leaks or fabricates capital. Any
  rounding remainder is assigned deterministically to the last strategy in sorted order.
- **Unsatisfiable is loud, never silent.** A fixed-weight policy asked to allocate to a
  strategy it has no weight for cannot honour the request; it raises rather than silently
  dropping the strategy or guessing a weight (doc 05 §9, "fail loud in research").

This slice ships the v1 default (:class:`EqualAllocation`) and one genuinely different
policy (:class:`FixedWeightAllocation`) to prove the seam. Volatility-parity and
performance-weighted policies — which need a per-decision statistics feed — are the
designed-for extension behind the same contract (doc 05 §11 item 1); adding one is a new
implementation, not a change to any consumer.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_DOWN, Decimal
from typing import Protocol

from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import StrategyId

# Allocations are settled to the paisa; the rounding remainder goes to the last
# strategy so the split sums to the budget exactly (see module docstring).
_PAISA = Decimal("0.01")


class CapitalAllocation(Protocol):
    """A pluggable rule for dividing capital across strategies (doc 05 §4.2).

    Given the strategies active for a decision and the total capital budget,
    returns the capital each strategy may deploy. Implementations must be
    deterministic — the same strategies and budget always yield the same split —
    and the returned amounts must sum to exactly the budget. Like the cost and
    slippage models, an allocation is *versioned* (doc 03 §10) so a run record can
    capture which allocation policy produced a result.
    """

    @property
    def version(self) -> str: ...

    def allocate(
        self, strategy_ids: Sequence[StrategyId], total_capital: Decimal
    ) -> Mapping[StrategyId, Decimal]: ...


def _validate_budget(total_capital: Decimal) -> None:
    if total_capital < 0:
        raise ContractViolation("total_capital must be non-negative")


def _settle(
    weights: Mapping[StrategyId, Decimal], total_capital: Decimal
) -> dict[StrategyId, Decimal]:
    """Split ``total_capital`` in proportion to ``weights``, summing exactly.

    Every strategy but the last receives its proportional share floored to the
    paisa; the last (in sorted-id order) receives the residual, so the allocations
    reconstruct the budget to the last unit rather than drifting by rounding error.
    ``weights`` must be positive and non-empty; callers validate that upstream.
    """
    total_weight = sum(weights.values(), start=Decimal(0))
    if total_weight <= 0:
        raise ContractViolation("allocation weights must sum to a positive value")
    ordered = sorted(weights, key=lambda sid: sid.value)
    allocations: dict[StrategyId, Decimal] = {}
    assigned = Decimal(0)
    for sid in ordered[:-1]:
        share = (total_capital * weights[sid] / total_weight).quantize(
            _PAISA, rounding=ROUND_DOWN
        )
        allocations[sid] = share
        assigned += share
    allocations[ordered[-1]] = total_capital - assigned
    return allocations


class EqualAllocation:
    """The v1 default: divide capital evenly across every active strategy.

    The neutral prior — absent a reason to favour one hypothesis over another,
    each commands the same capital (doc 05 §11 item 1). An empty strategy set
    yields an empty split (no strategies, nothing to fund); a single strategy
    receives the whole budget, so the multi-strategy engine degenerates cleanly to
    the single-strategy case.
    """

    _VERSION = "equal-allocation/1.0"

    @property
    def version(self) -> str:
        return self._VERSION

    def allocate(
        self, strategy_ids: Sequence[StrategyId], total_capital: Decimal
    ) -> Mapping[StrategyId, Decimal]:
        _validate_budget(total_capital)
        unique = set(strategy_ids)
        if not unique:
            return {}
        return _settle({sid: Decimal(1) for sid in unique}, total_capital)


class FixedWeightAllocation:
    """Split capital by fixed, researcher-chosen weights (doc 05 §4.2).

    A deliberate, static conviction about relative capital — "twice as much to A as
    to B" — expressed once and applied every decision. Weights are normalised, so
    only their ratios matter. Asked to allocate to a strategy the policy has no
    weight for, it *raises*: an unfunded strategy in the active set is a wiring
    mistake to surface, not to paper over with a guessed weight or a silent drop
    (doc 05 §9). Strategies with a weight but absent from a given decision simply do
    not appear in that split.
    """

    def __init__(self, weights: Mapping[StrategyId, Decimal]) -> None:
        if not weights:
            raise ContractViolation("FixedWeightAllocation requires at least one weight")
        for sid, weight in weights.items():
            if weight <= 0:
                raise ContractViolation(f"weight for {sid} must be positive")
        self._weights = dict(weights)

    @property
    def version(self) -> str:
        # The weights are part of the identity: two fixed-weight policies with
        # different splits are different capital hypotheses and the record must
        # tell them apart.
        body = ",".join(
            f"{sid.value}={weight}"
            for sid, weight in sorted(self._weights.items(), key=lambda kv: kv[0].value)
        )
        return f"fixed-weight/{body}/1.0"

    def allocate(
        self, strategy_ids: Sequence[StrategyId], total_capital: Decimal
    ) -> Mapping[StrategyId, Decimal]:
        _validate_budget(total_capital)
        unique = set(strategy_ids)
        if not unique:
            return {}
        missing = sorted(sid.value for sid in unique if sid not in self._weights)
        if missing:
            raise ContractViolation(
                f"FixedWeightAllocation has no weight for strategies {missing}"
            )
        return _settle({sid: self._weights[sid] for sid in unique}, total_capital)
