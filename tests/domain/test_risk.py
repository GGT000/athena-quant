"""Risk Engine tests (doc 05 §5).

These assert the properties that make the Risk Engine the platform's defining safety
gate: it is independent and deterministic, it composes rules into one binding verdict,
it fails *safe* when a target cannot be evaluated, and a tripped kill-switch rejects
everything until a human resets it. Assertions target the concrete classes, never the
``RiskRule`` Protocol.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from algroww.domain.portfolio import TargetPortfolio
from algroww.domain.risk import (
    KillSwitch,
    MaxPositionValueRule,
    MaxWeightRule,
    RiskDecision,
    RiskEngine,
    RiskState,
    RuleResult,
)
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")


def _target(**quantities: int) -> TargetPortfolio:
    return TargetPortfolio(quantities={Symbol(name): qty for name, qty in quantities.items()})


def _state(**prices: str) -> RiskState:
    return RiskState(prices={Symbol(name): Decimal(value) for name, value in prices.items()})


# --- Verdict composition ----------------------------------------------------
def test_empty_engine_approves_but_is_still_a_gate() -> None:
    verdict = RiskEngine().evaluate(_target(AAA=10), _state(AAA="100"))
    assert verdict.decision is RiskDecision.APPROVE
    assert verdict.is_approved
    assert verdict.reasons == ()


def test_engine_approves_when_every_rule_passes() -> None:
    engine = RiskEngine(
        rules=[MaxWeightRule(Decimal("0.9")), MaxPositionValueRule(Decimal(10_000))]
    )
    verdict = engine.evaluate(_target(AAA=10, BBB=10), _state(AAA="100", BBB="100"))
    assert verdict.is_approved


def test_engine_composes_every_failing_reason() -> None:
    # Both rules reject: the value cap is far below the position notional, and the
    # weight cap is far below a single-name (100%) concentration.
    engine = RiskEngine(
        rules=[MaxWeightRule(Decimal("0.5")), MaxPositionValueRule(Decimal(1))]
    )
    verdict = engine.evaluate(_target(AAA=10), _state(AAA="100"))
    assert verdict.decision is RiskDecision.REJECT
    assert len(verdict.reasons) == 2


# --- Concentration rule -----------------------------------------------------
def test_max_weight_rejects_over_concentration() -> None:
    # A single name is 100% of gross; a 0.6 cap must reject it.
    rule = MaxWeightRule(Decimal("0.6"))
    result = rule.evaluate(_target(AAA=10), _state(AAA="100"))
    assert not result.passed


def test_max_weight_approves_within_cap() -> None:
    # Two equal positions -> 50% each; a 0.6 cap admits them.
    rule = MaxWeightRule(Decimal("0.6"))
    result = rule.evaluate(_target(AAA=10, BBB=10), _state(AAA="100", BBB="100"))
    assert result.passed


def test_max_weight_rejects_invalid_cap() -> None:
    with pytest.raises(ContractViolation):
        MaxWeightRule(Decimal("1.5"))
    with pytest.raises(ContractViolation):
        MaxWeightRule(Decimal(0))


# --- Per-position value rule ------------------------------------------------
def test_max_position_value_rejects_over_cap() -> None:
    rule = MaxPositionValueRule(Decimal(500))
    result = rule.evaluate(_target(AAA=10), _state(AAA="100"))  # 1000 > 500
    assert not result.passed


def test_max_position_value_approves_within_cap() -> None:
    rule = MaxPositionValueRule(Decimal(2000))
    result = rule.evaluate(_target(AAA=10), _state(AAA="100"))  # 1000 <= 2000
    assert result.passed


def test_max_position_value_rejects_invalid_cap() -> None:
    with pytest.raises(ContractViolation):
        MaxPositionValueRule(Decimal(0))


# --- Fail-safe: un-evaluable -> reject, never approve on uncertainty --------
def test_max_weight_fails_safe_on_missing_price() -> None:
    rule = MaxWeightRule(Decimal("0.9"))
    result = rule.evaluate(_target(AAA=10), _state(BBB="100"))  # no price for AAA
    assert not result.passed


def test_max_position_value_fails_safe_on_missing_price() -> None:
    rule = MaxPositionValueRule(Decimal(10_000))
    result = rule.evaluate(_target(AAA=10), _state(BBB="100"))
    assert not result.passed


def test_engine_rejects_when_a_target_cannot_be_valued() -> None:
    engine = RiskEngine(rules=[MaxWeightRule(Decimal("0.9"))])
    verdict = engine.evaluate(_target(AAA=10), _state())  # no prices at all
    assert verdict.decision is RiskDecision.REJECT


# --- Kill-switch: short-circuit, first-reason, human-only reset -------------
def test_tripped_kill_switch_rejects_before_any_rule_runs() -> None:
    switch = KillSwitch()
    switch.trip("daily loss limit breached")
    # An empty rule set would otherwise approve; the trip overrides it.
    engine = RiskEngine(kill_switch=switch)
    verdict = engine.evaluate(_target(AAA=10), _state(AAA="100"))
    assert verdict.decision is RiskDecision.REJECT
    assert "daily loss limit breached" in verdict.reasons[0]


def test_no_rules_plus_tripped_switch_still_rejects() -> None:
    # The composition an operator is most likely to misread as "no rules -> no
    # gate": a permissive engine with *no* rules must still reject while its
    # kill-switch is tripped. The switch is belt-and-braces, independent of rules.
    switch = KillSwitch()
    switch.trip("manual halt")
    engine = RiskEngine(rules=(), kill_switch=switch)
    verdict = engine.evaluate(_target(AAA=10), _state(AAA="100"))
    assert verdict.decision is RiskDecision.REJECT
    # And with the switch reset, the same empty engine approves again.
    switch.reset()
    assert engine.evaluate(_target(AAA=10), _state(AAA="100")).is_approved


def test_kill_switch_preserves_first_reason() -> None:
    switch = KillSwitch()
    switch.trip("root cause")
    switch.trip("later, less useful reason")
    assert switch.reason == "root cause"


def test_kill_switch_reset_restores_approval() -> None:
    switch = KillSwitch()
    switch.trip("halt")
    engine = RiskEngine(kill_switch=switch)
    assert not engine.evaluate(_target(AAA=10), _state(AAA="100")).is_approved

    switch.reset()  # human-only action
    assert engine.evaluate(_target(AAA=10), _state(AAA="100")).is_approved


def test_kill_switch_trip_requires_a_reason() -> None:
    with pytest.raises(ContractViolation):
        KillSwitch().trip("   ")


# --- Rule-result contract ---------------------------------------------------
def test_failing_rule_result_requires_a_reason() -> None:
    with pytest.raises(ContractViolation):
        RuleResult.fail("")


# --- Determinism / independence ---------------------------------------------
def test_same_target_and_state_yield_the_same_verdict() -> None:
    engine = RiskEngine(rules=[MaxWeightRule(Decimal("0.6")), MaxPositionValueRule(Decimal(500))])
    target = _target(AAA=10)
    state = _state(AAA="100")
    assert engine.evaluate(target, state) == engine.evaluate(target, state)
