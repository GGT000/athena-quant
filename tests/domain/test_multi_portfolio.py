"""Multi-strategy Portfolio Engine tests (doc 05 s4.2).

These pin the general case of portfolio construction: capital is split across strategies
by a pluggable allocation, each slice is sized by the shared constructor, and the
per-strategy targets are netted into one coherent book. The headline properties are
netting (two strategies wanting one instrument combine, never compete), degeneration to
the single-strategy engine, allocation actually shaping the book, and determinism
independent of strategy iteration order.
"""

from __future__ import annotations

from decimal import Decimal

from algroww.domain.allocation import EqualAllocation, FixedWeightAllocation
from algroww.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioEngine,
    TargetPortfolio,
    WeightedConstructor,
)
from algroww.domain.strategy import Intent
from algroww.foundation.core.identifiers import StrategyId, Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")
_S1 = StrategyId("s1")
_S2 = StrategyId("s2")


def _multi(
    capital: str,
    *,
    allocation: EqualAllocation | FixedWeightAllocation | None = None,
) -> MultiStrategyPortfolioEngine:
    return MultiStrategyPortfolioEngine(
        capital=Decimal(capital),
        allocation=allocation if allocation is not None else EqualAllocation(),
        constructor=WeightedConstructor(),
    )


def test_overlapping_positions_are_netted_into_one_book() -> None:
    # Two strategies each get half of 200000 and both target AAA fully at price 200:
    # 100000/200 = 500 shares each, netted to 1000 -- one combined position, not two.
    target = _multi("200000").propose(
        {
            _S1: Intent(target_weights={_A: Decimal(1)}),
            _S2: Intent(target_weights={_A: Decimal(1)}),
        },
        prices={_A: Decimal(200)},
    )
    assert target == TargetPortfolio(quantities={_A: 1000})


def test_netted_multi_equals_single_strategy_with_full_capital() -> None:
    # Two equally funded strategies both fully long AAA reconstruct exactly what one
    # strategy with the whole budget would target -- the degenerate-case identity.
    intent = Intent(target_weights={_A: Decimal(1)})
    single = PortfolioEngine(
        capital=Decimal(200_000), constructor=WeightedConstructor()
    ).propose(intent, prices={_A: Decimal(200)})
    multi = _multi("200000").propose(
        {_S1: intent, _S2: intent}, prices={_A: Decimal(200)}
    )
    assert multi == single


def test_distinct_positions_are_combined() -> None:
    # S1 -> AAA, S2 -> BBB; each funded 100000, each priced 100 -> 1000 shares apiece.
    target = _multi("200000").propose(
        {
            _S1: Intent(target_weights={_A: Decimal(1)}),
            _S2: Intent(target_weights={_B: Decimal(1)}),
        },
        prices={_A: Decimal(100), _B: Decimal(100)},
    )
    assert target == TargetPortfolio(quantities={_A: 1000, _B: 1000})


def test_allocation_shapes_the_book() -> None:
    # 3:1 capital split of 200000 -> 150000 / 50000; both fully long their own name
    # at price 100 -> 1500 / 500 shares. The allocation, not the intent, sets the mix.
    policy = FixedWeightAllocation({_S1: Decimal(3), _S2: Decimal(1)})
    target = _multi("200000", allocation=policy).propose(
        {
            _S1: Intent(target_weights={_A: Decimal(1)}),
            _S2: Intent(target_weights={_B: Decimal(1)}),
        },
        prices={_A: Decimal(100), _B: Decimal(100)},
    )
    assert target == TargetPortfolio(quantities={_A: 1500, _B: 500})


def test_single_strategy_through_multi_engine() -> None:
    target = _multi("200000").propose(
        {_S1: Intent(target_weights={_A: Decimal(1)})}, prices={_A: Decimal(200)}
    )
    assert target == TargetPortfolio(quantities={_A: 1000})


def test_empty_intents_yield_empty_book() -> None:
    assert _multi("200000").propose({}, prices={}) == TargetPortfolio(quantities={})


def test_netted_book_is_independent_of_strategy_iteration_order() -> None:
    # The *netted book* is order-independent: _settle and propose both sort by
    # StrategyId.value and netting is summation, which commutes. (Per-strategy
    # allocation is not order-independent under EqualAllocation when the residual
    # paisa doesn't divide evenly -- the last id in sort order absorbs it -- but the
    # combined book is, which is what this asserts.)
    forward = _multi("200000").propose(
        {
            _S1: Intent(target_weights={_A: Decimal(1)}),
            _S2: Intent(target_weights={_A: Decimal(1)}),
        },
        prices={_A: Decimal(200)},
    )
    reverse = _multi("200000").propose(
        {
            _S2: Intent(target_weights={_A: Decimal(1)}),
            _S1: Intent(target_weights={_A: Decimal(1)}),
        },
        prices={_A: Decimal(200)},
    )
    assert forward == reverse


def test_proposal_is_deterministic() -> None:
    intents = {
        _S1: Intent(target_weights={_A: Decimal(2), _B: Decimal(1)}),
        _S2: Intent(target_weights={_A: Decimal(1)}),
    }
    prices = {_A: Decimal(150), _B: Decimal(150)}
    first = _multi("300000").propose(intents, prices)
    second = _multi("300000").propose(intents, prices)
    assert first == second


def test_unpriced_name_is_skipped_across_the_book() -> None:
    # BBB is unpriced: S2 sizes nothing (fail-safe), S1 sizes AAA against its slice.
    target = _multi("200000").propose(
        {
            _S1: Intent(target_weights={_A: Decimal(1)}),
            _S2: Intent(target_weights={_B: Decimal(1)}),
        },
        prices={_A: Decimal(100)},
    )
    assert target == TargetPortfolio(quantities={_A: 1000})
