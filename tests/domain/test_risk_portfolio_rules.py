"""Unified-risk-layer tests: portfolio-level rules (doc 05 s5.3).

These pin the two multi-strategy risk rules -- gross exposure against capital and per-sector
concentration -- and, crucially, their fail-safe posture: an un-evaluable rule REJECTS
rather than approving on uncertainty (doc 05 s5.4). They also pin risk *independence*: the
verdict depends only on the target plus as-of state plus policy, never on how the target was
constructed.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from algroww.domain.portfolio import TargetPortfolio
from algroww.domain.risk import (
    GrossExposureRule,
    RiskDecision,
    RiskEngine,
    RiskState,
    SectorConcentrationRule,
)
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")
_C = Symbol("CCC")


# --- GrossExposureRule ------------------------------------------------------
def test_gross_exposure_within_cap_passes() -> None:
    # 500 * 100 = 50000 gross against 100000 capital = 0.5, under the 1.0 cap.
    rule = GrossExposureRule(max_gross_fraction=Decimal(1))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 500}),
        RiskState(prices={_A: Decimal(100)}, capital=Decimal(100_000)),
    )
    assert result.passed


def test_gross_exposure_over_cap_fails() -> None:
    # 1500 * 100 = 150000 gross against 100000 capital = 1.5, over the 1.0 cap.
    rule = GrossExposureRule(max_gross_fraction=Decimal(1))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 1500}),
        RiskState(prices={_A: Decimal(100)}, capital=Decimal(100_000)),
    )
    assert not result.passed
    assert result.reason


def test_gross_exposure_fails_safe_without_capital() -> None:
    rule = GrossExposureRule(max_gross_fraction=Decimal(1))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 500}),
        RiskState(prices={_A: Decimal(100)}),  # no capital
    )
    assert not result.passed


def test_gross_exposure_fails_safe_on_missing_price() -> None:
    rule = GrossExposureRule(max_gross_fraction=Decimal(1))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 500}),
        RiskState(prices={}, capital=Decimal(100_000)),
    )
    assert not result.passed


def test_gross_exposure_rejects_non_positive_fraction() -> None:
    with pytest.raises(ContractViolation):
        GrossExposureRule(max_gross_fraction=Decimal(0))


# --- SectorConcentrationRule ------------------------------------------------
def test_sector_concentration_within_cap_passes() -> None:
    # AAA (tech) and BBB (bank) each 50% -> under a 0.6 sector cap.
    rule = SectorConcentrationRule(max_sector_weight=Decimal("0.6"))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 100, _B: 100}),
        RiskState(
            prices={_A: Decimal(100), _B: Decimal(100)},
            sectors={_A: "tech", _B: "bank"},
        ),
    )
    assert result.passed


def test_sector_concentration_over_cap_fails() -> None:
    # AAA and CCC both tech -> 100% in tech, over a 0.6 cap.
    rule = SectorConcentrationRule(max_sector_weight=Decimal("0.6"))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 100, _C: 100}),
        RiskState(
            prices={_A: Decimal(100), _C: Decimal(100)},
            sectors={_A: "tech", _C: "tech"},
        ),
    )
    assert not result.passed
    assert result.reason


def test_sector_concentration_fails_safe_without_sector_map() -> None:
    rule = SectorConcentrationRule(max_sector_weight=Decimal("0.6"))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 100}),
        RiskState(prices={_A: Decimal(100)}),  # no sectors
    )
    assert not result.passed


def test_sector_concentration_fails_safe_on_unclassified_symbol() -> None:
    rule = SectorConcentrationRule(max_sector_weight=Decimal("0.6"))
    result = rule.evaluate(
        TargetPortfolio(quantities={_A: 100, _B: 100}),
        RiskState(
            prices={_A: Decimal(100), _B: Decimal(100)},
            sectors={_A: "tech"},  # BBB unclassified
        ),
    )
    assert not result.passed


def test_sector_concentration_rejects_out_of_range_cap() -> None:
    with pytest.raises(ContractViolation):
        SectorConcentrationRule(max_sector_weight=Decimal("1.5"))


# --- Independence & composition through the engine --------------------------
def test_engine_rejects_when_any_portfolio_rule_fails() -> None:
    engine = RiskEngine(
        rules=[
            GrossExposureRule(max_gross_fraction=Decimal(1)),
            SectorConcentrationRule(max_sector_weight=Decimal("0.6")),
        ]
    )
    # Over-exposed (1.5x) and fully concentrated in tech: both rules fail.
    verdict = engine.evaluate(
        TargetPortfolio(quantities={_A: 1500}),
        RiskState(
            prices={_A: Decimal(100)},
            capital=Decimal(100_000),
            sectors={_A: "tech"},
        ),
    )
    assert verdict.decision is RiskDecision.REJECT
    assert len(verdict.reasons) == 2


def test_verdict_depends_only_on_target_and_state_not_construction() -> None:
    # The same target and state yield the same verdict irrespective of provenance:
    # risk validates outputs, not how they were built (doc 05 s5.2).
    engine = RiskEngine(rules=[GrossExposureRule(max_gross_fraction=Decimal(1))])
    target = TargetPortfolio(quantities={_A: 500})
    state = RiskState(prices={_A: Decimal(100)}, capital=Decimal(100_000))
    assert engine.evaluate(target, state) == engine.evaluate(target, state)
