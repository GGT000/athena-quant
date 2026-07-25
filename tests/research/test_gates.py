"""Promotion gate tests (doc 08 §7, §11).

The invariants under test are doc 08 §11's gate-authority and risk-independence mandates:
capital-affecting gates cannot auto-advance and cannot advance without a Risk consult and a
recorded *human* approval; AI cannot approve a capital gate; the gate cannot override a Risk
refusal; and every gate fails closed on any uncertainty (doc 08 §10). Non-capital gates
advance automatically when their recorded criteria are met.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from algroww.domain.risk import RiskDecision, RiskVerdict
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId
from algroww.research.gates import (
    Approval,
    ApprovalActor,
    ApprovalActorKind,
    MetricThreshold,
    MultipleTestingCleared,
    PromotionEvidence,
    PromotionGate,
)
from algroww.research.multiple_testing import MultipleTestingVerdict, SearchBreadth

_NOW = datetime(2024, 6, 1, 10, 0, tzinfo=UTC)


def _human() -> Approval:
    return Approval(
        actor=ApprovalActor(kind=ApprovalActorKind.HUMAN, name="researcher"),
        approved_at=_NOW,
        note="reviewed the walk-forward evidence",
    )


def _ai() -> Approval:
    return Approval(
        actor=ApprovalActor(kind=ApprovalActorKind.AI, name="assistant"),
        approved_at=_NOW,
        note="looks good",
    )


def _approve() -> RiskVerdict:
    return RiskVerdict(decision=RiskDecision.APPROVE)


def _reject() -> RiskVerdict:
    return RiskVerdict(decision=RiskDecision.REJECT, reasons=("position too large",))


def _passing_mt() -> MultipleTestingVerdict:
    breadth = SearchBreadth(
        family_root=HypothesisId("root"),
        hypotheses_registered=1,
        hypotheses_tried=1,
        runs_tried=1,
    )
    return MultipleTestingVerdict(
        passed=True,
        score=Decimal("2.0"),
        base_bar=Decimal("1.0"),
        required_bar=Decimal("1.0"),
        breadth=breadth,
        adjustment_version="none/1.0",
    )


def _strong_evidence() -> PromotionEvidence:
    return PromotionEvidence(
        metrics={"sharpe": Decimal("1.8"), "oos_return": Decimal("0.15")},
        multiple_testing=_passing_mt(),
    )


# --- Automatic gates: criteria alone ------------------------------------------


def test_automatic_gate_advances_when_criteria_met() -> None:
    gate = PromotionGate.automatic(
        "historical->walk-forward",
        criteria=[MetricThreshold("sharpe", Decimal("1.0"))],
    )
    decision = gate.decide(_strong_evidence())
    assert decision.approved
    assert decision.authority_satisfied


def test_automatic_gate_refuses_when_a_criterion_is_unmet() -> None:
    gate = PromotionGate.automatic(
        "historical->walk-forward",
        criteria=[MetricThreshold("sharpe", Decimal("2.5"))],
    )
    decision = gate.decide(_strong_evidence())
    assert not decision.approved
    assert any("below" in reason for reason in decision.reasons)


def test_missing_metric_fails_closed_not_open() -> None:
    gate = PromotionGate.automatic(
        "historical->walk-forward",
        criteria=[MetricThreshold("nonexistent", Decimal("0"))],
    )
    decision = gate.decide(_strong_evidence())
    assert not decision.approved
    assert any("unavailable" in reason for reason in decision.reasons)


def test_multiple_testing_criterion_requires_a_verdict() -> None:
    gate = PromotionGate.automatic("wf", criteria=[MultipleTestingCleared()])
    without = gate.decide(PromotionEvidence(metrics={"sharpe": Decimal("2")}))
    assert not without.approved
    with_verdict = gate.decide(_strong_evidence())
    assert with_verdict.approved


# --- Human-review gate (paper): needs a human, but no capital -----------------


def test_human_review_gate_needs_a_human_approval() -> None:
    gate = PromotionGate.human_review(
        "walk-forward->paper", criteria=[MetricThreshold("sharpe", Decimal("1.0"))]
    )
    # Criteria met but no approval -> refuse (fail closed).
    assert not gate.decide(_strong_evidence()).approved
    # With a human approval -> advance. No Risk consult is required at this non-capital gate.
    assert gate.decide(_strong_evidence(), approval=_human()).approved


# --- Capital gates: the hard safety line --------------------------------------


def _capital_gate() -> PromotionGate:
    return PromotionGate.capital(
        "paper->small-capital",
        criteria=[MetricThreshold("live_vs_expected", Decimal("0.8"))],
    )


def _capital_evidence() -> PromotionEvidence:
    return PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")})


def test_capital_gate_never_auto_advances() -> None:
    gate = _capital_gate()
    # Criteria met, but neither Risk consult nor human approval supplied.
    decision = gate.decide(_capital_evidence())
    assert not decision.approved
    assert not decision.authority_satisfied


def test_capital_gate_needs_both_risk_and_human() -> None:
    gate = _capital_gate()
    # Human approval but no Risk consult -> fail closed.
    assert not gate.decide(_capital_evidence(), approval=_human()).approved
    # Risk consult but no human approval -> fail closed.
    assert not gate.decide(_capital_evidence(), risk_verdict=_approve()).approved
    # Both present and passing -> advance.
    assert gate.decide(
        _capital_evidence(), approval=_human(), risk_verdict=_approve()
    ).approved


def test_ai_cannot_approve_a_capital_gate() -> None:
    gate = _capital_gate()
    decision = gate.decide(
        _capital_evidence(), approval=_ai(), risk_verdict=_approve()
    )
    assert not decision.approved
    assert any("only a human" in reason for reason in decision.reasons)


def test_gate_cannot_override_a_risk_refusal() -> None:
    gate = _capital_gate()
    # Everything else is perfect, but Risk refuses -> gate must refuse.
    decision = gate.decide(
        _capital_evidence(), approval=_human(), risk_verdict=_reject()
    )
    assert not decision.approved
    assert any("cannot override risk" in reason for reason in decision.reasons)
    assert decision.risk_verdict is not None
    assert not decision.risk_verdict.is_approved


def test_capital_gate_records_the_full_decision() -> None:
    gate = _capital_gate()
    decision = gate.decide(
        _capital_evidence(), approval=_human(), risk_verdict=_approve()
    )
    assert decision.gate_name == "paper->small-capital"
    assert decision.approval is not None
    assert decision.risk_verdict is not None
    assert len(decision.criteria_results) == 1
    assert gate.is_capital


# --- Value-object guards ------------------------------------------------------


def test_approval_requires_aware_timestamp_and_note() -> None:
    actor = ApprovalActor(kind=ApprovalActorKind.HUMAN, name="r")
    with pytest.raises(ContractViolation, match="timezone-aware"):
        Approval(actor=actor, approved_at=datetime(2024, 1, 1, 10, 0), note="x")  # noqa: DTZ001
    with pytest.raises(ContractViolation, match="note must be non-empty"):
        Approval(actor=actor, approved_at=_NOW, note="  ")


def test_gate_name_must_be_non_empty() -> None:
    with pytest.raises(ContractViolation, match="gate name"):
        PromotionGate.automatic("  ", criteria=[])
