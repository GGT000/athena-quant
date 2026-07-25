"""Capital-allocation contract tests (doc 05 s4.2).

These pin the split's invariants: it is exact (sums to the budget to the paisa),
deterministic, degenerates cleanly to the single-strategy case, and fails loud when a
fixed-weight policy is asked to fund a strategy it has no conviction about.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from algroww.domain.allocation import (
    EqualAllocation,
    FixedWeightAllocation,
)
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import StrategyId

_A = StrategyId("alpha")
_B = StrategyId("bravo")
_C = StrategyId("charlie")


def test_equal_allocation_splits_evenly_and_sums_exactly() -> None:
    split = EqualAllocation().allocate([_A, _B], Decimal(100_000))
    assert split == {_A: Decimal("50000.00"), _B: Decimal("50000.00")}
    assert sum(split.values()) == Decimal(100_000)


def test_equal_allocation_is_exact_even_when_indivisible() -> None:
    # 100000 / 3 does not divide to the paisa; the residual lands on the last
    # strategy in sorted order so the split still reconstructs the budget exactly.
    split = EqualAllocation().allocate([_A, _B, _C], Decimal(100_000))
    assert sum(split.values()) == Decimal(100_000)
    assert split[_A] == Decimal("33333.33")
    assert split[_B] == Decimal("33333.33")
    assert split[_C] == Decimal("33333.34")


def test_single_strategy_receives_the_whole_budget() -> None:
    split = EqualAllocation().allocate([_A], Decimal(100_000))
    assert split == {_A: Decimal(100_000)}


def test_empty_strategy_set_yields_empty_split() -> None:
    assert EqualAllocation().allocate([], Decimal(100_000)) == {}


def test_duplicate_strategy_ids_are_collapsed() -> None:
    split = EqualAllocation().allocate([_A, _A, _B], Decimal(100_000))
    assert set(split) == {_A, _B}
    assert sum(split.values()) == Decimal(100_000)


def test_equal_allocation_is_deterministic() -> None:
    first = EqualAllocation().allocate([_A, _B, _C], Decimal(999_999))
    second = EqualAllocation().allocate([_A, _B, _C], Decimal(999_999))
    assert first == second


def test_fixed_weight_splits_by_ratio_and_sums_exactly() -> None:
    # 3:1 of 100000 -> 75000 / 25000.
    policy = FixedWeightAllocation({_A: Decimal(3), _B: Decimal(1)})
    split = policy.allocate([_A, _B], Decimal(100_000))
    assert split == {_A: Decimal("75000.00"), _B: Decimal("25000.00")}
    assert sum(split.values()) == Decimal(100_000)


def test_fixed_weight_normalises_absolute_weights() -> None:
    # Weights need not sum to one; only their ratio matters.
    policy = FixedWeightAllocation({_A: Decimal(30), _B: Decimal(10)})
    split = policy.allocate([_A, _B], Decimal(100_000))
    assert split == {_A: Decimal("75000.00"), _B: Decimal("25000.00")}


def test_fixed_weight_only_funds_active_strategies() -> None:
    # A weight exists for C, but C is not in this decision's active set, so it is
    # absent from the split — and the active pair still sums to the budget.
    policy = FixedWeightAllocation({_A: Decimal(1), _B: Decimal(1), _C: Decimal(2)})
    split = policy.allocate([_A, _B], Decimal(100_000))
    assert set(split) == {_A, _B}
    assert sum(split.values()) == Decimal(100_000)


def test_fixed_weight_rejects_unfunded_strategy() -> None:
    # C is active but the policy has no weight for it: unsatisfiable, halt loud.
    policy = FixedWeightAllocation({_A: Decimal(1), _B: Decimal(1)})
    with pytest.raises(ContractViolation):
        policy.allocate([_A, _C], Decimal(100_000))


def test_fixed_weight_rejects_non_positive_weight() -> None:
    with pytest.raises(ContractViolation):
        FixedWeightAllocation({_A: Decimal(0)})


def test_fixed_weight_rejects_empty_weights() -> None:
    with pytest.raises(ContractViolation):
        FixedWeightAllocation({})


def test_allocations_reject_negative_capital() -> None:
    with pytest.raises(ContractViolation):
        EqualAllocation().allocate([_A], Decimal(-1))


def test_version_captures_policy_identity() -> None:
    assert EqualAllocation().version == "equal-allocation/1.0"
    # Two fixed-weight policies with different splits have different versions.
    v1 = FixedWeightAllocation({_A: Decimal(1), _B: Decimal(1)}).version
    v2 = FixedWeightAllocation({_A: Decimal(3), _B: Decimal(1)}).version
    assert v1 != v2
    assert v1.startswith("fixed-weight/")
