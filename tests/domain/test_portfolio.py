"""Portfolio Engine tests (doc 05): relative intent becomes an absolute target.

These pin the *proposal* half of doc 05 — capital + as-of prices + relative weights ->
whole-share targets — and its invariants: deterministic sizing, lot rounding that never
over-commits, fail-safe skipping of un-priced names, and empty-in/empty-out.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from algroww.domain.portfolio import (
    PortfolioEngine,
    TargetPortfolio,
    WeightedConstructor,
)
from algroww.domain.strategy import Intent
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")


def _engine(capital: str, *, lot_size: int = 1) -> PortfolioEngine:
    return PortfolioEngine(
        capital=Decimal(capital),
        constructor=WeightedConstructor(lot_size=lot_size),
    )


def test_full_weight_single_name_sizes_against_capital() -> None:
    target = _engine("200000").propose(
        Intent(target_weights={_A: Decimal(1)}), prices={_A: Decimal(200)}
    )
    assert target == TargetPortfolio(quantities={_A: 1000})


def test_weights_are_normalised_across_names() -> None:
    # 3:1 split of 100000 -> 75000 / 25000; at price 100 -> 750 / 250 shares.
    target = _engine("100000").propose(
        Intent(target_weights={_A: Decimal(3), _B: Decimal(1)}),
        prices={_A: Decimal(100), _B: Decimal(100)},
    )
    assert target == TargetPortfolio(quantities={_A: 750, _B: 250})


def test_shares_round_down_to_lot_and_never_overcommit() -> None:
    # 100000 / 300 = 333.3 shares; at lot 50 that floors to 300, not 350.
    target = _engine("100000", lot_size=50).propose(
        Intent(target_weights={_A: Decimal(1)}), prices={_A: Decimal(300)}
    )
    assert target == TargetPortfolio(quantities={_A: 300})


def test_unpriced_name_is_skipped_not_guessed() -> None:
    # _B has intent but no as-of price: fail safe, size only what is priced.
    target = _engine("100000").propose(
        Intent(target_weights={_A: Decimal(1), _B: Decimal(1)}),
        prices={_A: Decimal(100)},
    )
    assert target == TargetPortfolio(quantities={_A: 1000})


def test_non_positive_weights_are_ignored() -> None:
    target = _engine("100000").propose(
        Intent(target_weights={_A: Decimal(1), _B: Decimal(0)}),
        prices={_A: Decimal(100), _B: Decimal(100)},
    )
    assert target == TargetPortfolio(quantities={_A: 1000})


def test_empty_intent_yields_empty_target() -> None:
    target = _engine("100000").propose(Intent(target_weights={}), prices={})
    assert target == TargetPortfolio(quantities={})


def test_capital_too_small_for_one_share_yields_no_position() -> None:
    target = _engine("50").propose(
        Intent(target_weights={_A: Decimal(1)}), prices={_A: Decimal(100)}
    )
    assert target == TargetPortfolio(quantities={})


def test_sizing_is_deterministic() -> None:
    intent = Intent(target_weights={_A: Decimal(2), _B: Decimal(1)})
    prices = {_A: Decimal(150), _B: Decimal(150)}
    first = _engine("300000").propose(intent, prices)
    second = _engine("300000").propose(intent, prices)
    assert first == second


def test_target_portfolio_rejects_negative_quantity() -> None:
    with pytest.raises(ContractViolation):
        TargetPortfolio(quantities={_A: -1})


def test_constructor_rejects_non_positive_lot() -> None:
    with pytest.raises(ContractViolation):
        WeightedConstructor(lot_size=0)
