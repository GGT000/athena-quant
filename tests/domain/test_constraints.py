"""Construction-constraint tests (doc 05 s4.3).

These pin the two postures a construction constraint may take -- *shape* the proposed book
or *halt loudly* when it cannot be satisfied -- and prove constraints are applied to the
final (post-netting) book by the Portfolio Engine, distinct from the independent risk gate.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from algroww.domain.allocation import EqualAllocation
from algroww.domain.constraints import (
    InvestableUniverse,
    MaxHoldings,
    PositionValueCap,
)
from algroww.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioEngine,
    TargetPortfolio,
    WeightedConstructor,
)
from algroww.domain.strategy import Intent
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import StrategyId, Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")
_C = Symbol("CCC")
_PRICES = {_A: Decimal(100), _B: Decimal(100), _C: Decimal(100)}


# --- InvestableUniverse -----------------------------------------------------
def test_investable_universe_passes_an_in_universe_target() -> None:
    target = TargetPortfolio(quantities={_A: 100})
    result = InvestableUniverse([_A, _B]).apply(target, _PRICES, Decimal(100_000))
    assert result == target


def test_investable_universe_halts_on_out_of_universe_name() -> None:
    target = TargetPortfolio(quantities={_A: 100, _C: 100})
    with pytest.raises(ContractViolation):
        InvestableUniverse([_A, _B]).apply(target, _PRICES, Decimal(100_000))


def test_investable_universe_rejects_empty_allowed_set() -> None:
    with pytest.raises(ContractViolation):
        InvestableUniverse([])


# --- MaxHoldings ------------------------------------------------------------
def test_max_holdings_passes_within_cap() -> None:
    target = TargetPortfolio(quantities={_A: 100, _B: 100})
    assert MaxHoldings(2).apply(target, _PRICES, Decimal(100_000)) == target


def test_max_holdings_halts_when_exceeded() -> None:
    target = TargetPortfolio(quantities={_A: 100, _B: 100, _C: 100})
    with pytest.raises(ContractViolation):
        MaxHoldings(2).apply(target, _PRICES, Decimal(100_000))


def test_max_holdings_rejects_non_positive_cap() -> None:
    with pytest.raises(ContractViolation):
        MaxHoldings(0)


# --- PositionValueCap -------------------------------------------------------
def test_position_value_cap_leaves_a_small_position_untouched() -> None:
    target = TargetPortfolio(quantities={_A: 100})  # notional 10000
    result = PositionValueCap(max_value=Decimal(50_000)).apply(
        target, _PRICES, Decimal(100_000)
    )
    assert result == target


def test_position_value_cap_sizes_a_large_position_down() -> None:
    # 1000 shares * 100 = 100000 notional, capped at 30000 -> 300 shares.
    target = TargetPortfolio(quantities={_A: 1000})
    result = PositionValueCap(max_value=Decimal(30_000)).apply(
        target, _PRICES, Decimal(100_000)
    )
    assert result == TargetPortfolio(quantities={_A: 300})


def test_position_value_cap_respects_lot_size() -> None:
    # cap 30000 / price 100 = 300 shares; at lot 50 that floors to 300 (a lot multiple).
    target = TargetPortfolio(quantities={_A: 1000})
    result = PositionValueCap(max_value=Decimal(32_000), lot_size=50).apply(
        target, _PRICES, Decimal(100_000)
    )
    # 32000/100 = 320 -> floor to lot 50 -> 300.
    assert result == TargetPortfolio(quantities={_A: 300})


def test_position_value_cap_drops_a_position_it_cannot_fund_one_lot_of() -> None:
    # cap below the price of a single lot -> the position sizes to zero and drops out.
    target = TargetPortfolio(quantities={_A: 100})
    result = PositionValueCap(max_value=Decimal(50)).apply(
        target, _PRICES, Decimal(100_000)
    )
    assert result == TargetPortfolio(quantities={})


def test_position_value_cap_halts_on_unpriced_position() -> None:
    target = TargetPortfolio(quantities={_A: 100})
    with pytest.raises(ContractViolation):
        PositionValueCap(max_value=Decimal(50_000)).apply(target, {}, Decimal(100_000))


def test_position_value_cap_rejects_non_positive_value() -> None:
    with pytest.raises(ContractViolation):
        PositionValueCap(max_value=Decimal(0))


# --- Engine integration -----------------------------------------------------
def test_single_engine_applies_constraints_after_construction() -> None:
    # Full-weight AAA against 100000 at price 100 -> 1000 shares, capped to 300.
    engine = PortfolioEngine(
        capital=Decimal(100_000),
        constructor=WeightedConstructor(),
        constraints=[PositionValueCap(max_value=Decimal(30_000))],
    )
    target = engine.propose(Intent(target_weights={_A: Decimal(1)}), {_A: Decimal(100)})
    assert target == TargetPortfolio(quantities={_A: 300})


def test_multi_engine_applies_constraints_to_the_netted_book() -> None:
    # Two strategies both fully long AAA net to 1000 shares (100000 notional); the
    # portfolio-level cap then sizes the *combined* book down to 300 -- proving the
    # constraint sees the netted total, not each strategy's slice.
    engine = MultiStrategyPortfolioEngine(
        capital=Decimal(200_000),
        allocation=EqualAllocation(),
        constructor=WeightedConstructor(),
        constraints=[PositionValueCap(max_value=Decimal(30_000))],
    )
    target = engine.propose(
        {
            StrategyId("s1"): Intent(target_weights={_A: Decimal(1)}),
            StrategyId("s2"): Intent(target_weights={_A: Decimal(1)}),
        },
        prices={_A: Decimal(100)},
    )
    assert target == TargetPortfolio(quantities={_A: 300})


def test_multi_engine_halts_when_a_constraint_is_infeasible() -> None:
    engine = MultiStrategyPortfolioEngine(
        capital=Decimal(200_000),
        allocation=EqualAllocation(),
        constructor=WeightedConstructor(),
        constraints=[MaxHoldings(1)],
    )
    with pytest.raises(ContractViolation):
        engine.propose(
            {
                StrategyId("s1"): Intent(target_weights={_A: Decimal(1)}),
                StrategyId("s2"): Intent(target_weights={_B: Decimal(1)}),
            },
            prices={_A: Decimal(100), _B: Decimal(100)},
        )


def test_constraints_compose_in_order() -> None:
    # Universe check passes, then value cap shapes -- both applied.
    engine = PortfolioEngine(
        capital=Decimal(100_000),
        constructor=WeightedConstructor(),
        constraints=[
            InvestableUniverse([_A]),
            PositionValueCap(max_value=Decimal(30_000)),
        ],
    )
    target = engine.propose(Intent(target_weights={_A: Decimal(1)}), {_A: Decimal(100)})
    assert target == TargetPortfolio(quantities={_A: 300})
