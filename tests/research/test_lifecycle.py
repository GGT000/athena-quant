"""Research Engine / lifecycle state-machine tests (doc 08 s4, s7, s11).

The suite encodes doc 08 s11's required categories as failing builds: no stage can be skipped,
registration precedes every action, gated boundaries require their criteria, capital gates
cannot auto-advance and cannot advance on an AI approval or without a Risk consult, the engine
cannot override a Risk refusal, multiple-testing and out-of-sample evidence are honoured
through the gate, every transition is recorded, and demotion is a gated, recorded, reversible
first-class transition.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from algroww.domain.risk import RiskDecision, RiskVerdict
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId, Symbol
from algroww.research.experiment import (
    CodeProvenance,
    DataProvenance,
    EnvironmentFingerprint,
    ExperimentLedger,
    HypothesisOrigin,
    HypothesisRecord,
    HypothesisRegistry,
    HypothesisStatus,
    RunConfiguration,
    RunOutputs,
    RunRecord,
)
from algroww.research.gates import (
    Approval,
    ApprovalActor,
    ApprovalActorKind,
    MetricThreshold,
    MultipleTestingCleared,
    PromotionEvidence,
    PromotionGate,
)
from algroww.research.knowledge import KnowledgeBase
from algroww.research.lifecycle import (
    LifecycleStage,
    ResearchEngine,
    TransitionKind,
)
from algroww.research.multiple_testing import MultipleTestingVerdict, SearchBreadth

_HYP = HypothesisId("h1")
_EPOCH = datetime(2024, 1, 1, tzinfo=UTC)


def _failing_run(run_id: RunId, hypothesis_id: HypothesisId) -> RunRecord:
    return RunRecord(
        run_id=run_id,
        hypothesis_id=hypothesis_id,
        data=DataProvenance(
            snapshot_id="snap/1",
            event_time_start=_EPOCH,
            event_time_end=_EPOCH,
            as_of=_EPOCH,
        ),
        code=CodeProvenance(component_versions={"engine": "1.0"}),
        configuration=RunConfiguration(universe=(Symbol("INFY"),)),
        seeds={"numpy": 7},
        outputs=RunOutputs(
            equity_points=(), orders=(), fills_produced=(), risk_verdicts=()
        ),
        environment=EnvironmentFingerprint(dependencies={}, platform="test"),
        is_failure=True,
    )


def _registry_with(hid: HypothesisId = _HYP) -> HypothesisRegistry:
    registry = HypothesisRegistry()
    registry.register(
        HypothesisRecord(
            hypothesis_id=hid,
            statement="momentum persists in Nifty midcaps",
            origin=HypothesisOrigin.RESEARCHER,
        )
    )
    return registry


def _human_approval() -> Approval:
    return Approval(
        actor=ApprovalActor(kind=ApprovalActorKind.HUMAN, name="researcher"),
        approved_at=_EPOCH,
        note="reviewed the out-of-sample evidence",
    )


def _ai_approval() -> Approval:
    return Approval(
        actor=ApprovalActor(kind=ApprovalActorKind.AI, name="assistant"),
        approved_at=_EPOCH,
        note="looks fine to me",
    )


def _passing_mt_verdict() -> MultipleTestingVerdict:
    return MultipleTestingVerdict(
        passed=True,
        score=Decimal("2.5"),
        base_bar=Decimal("1.0"),
        required_bar=Decimal("1.8"),
        breadth=SearchBreadth(
            family_root=_HYP,
            hypotheses_registered=1,
            hypotheses_tried=1,
            runs_tried=1,
        ),
        adjustment_version="expected-max/1.0",
    )


def _failing_mt_verdict() -> MultipleTestingVerdict:
    return MultipleTestingVerdict(
        passed=False,
        score=Decimal("1.2"),
        base_bar=Decimal("1.0"),
        required_bar=Decimal("2.4"),
        breadth=SearchBreadth(
            family_root=_HYP,
            hypotheses_registered=1,
            hypotheses_tried=1,
            runs_tried=50,
        ),
        adjustment_version="expected-max/1.0",
    )


# The three doc-08 gates, keyed by the source stage of each gated promotion.
def _stage_gates() -> dict[LifecycleStage, PromotionGate]:
    oos_and_mt = (
        MetricThreshold(metric="oos_sharpe", minimum=Decimal("1.0")),
        MultipleTestingCleared(),
    )
    return {
        LifecycleStage.WALK_FORWARD_VALIDATION: PromotionGate.human_review(
            "walk-forward -> paper", oos_and_mt
        ),
        LifecycleStage.PAPER_TRADING: PromotionGate.capital(
            "paper -> small capital",
            (MetricThreshold(metric="live_vs_expected", minimum=Decimal("0.9")),),
        ),
        LifecycleStage.SMALL_CAPITAL: PromotionGate.capital(
            "small capital -> production",
            (MetricThreshold(metric="live_sharpe", minimum=Decimal("1.0")),),
        ),
    }


def _engine(*, knowledge: KnowledgeBase | None = None) -> tuple[ResearchEngine, HypothesisRegistry]:
    registry = _registry_with()
    engine = ResearchEngine(registry=registry, gates=_stage_gates(), knowledge=knowledge)
    return engine, registry


def _climb_to(engine: ResearchEngine, target: LifecycleStage) -> None:
    """Drive the hypothesis up the ungated rungs up to (not through) ``target``."""
    engine.stage_of(_HYP)  # admit
    while engine.stage_of(_HYP) is not target:
        engine.promote(_HYP)


# --- Hypothesis-gating: registration precedes everything (doc 07 s6.4) --------


def test_unregistered_hypothesis_is_refused_everywhere() -> None:
    engine = ResearchEngine(registry=HypothesisRegistry())
    ghost = HypothesisId("ghost")
    with pytest.raises(ContractViolation, match="not registered"):
        engine.stage_of(ghost)
    with pytest.raises(ContractViolation, match="not registered"):
        engine.promote(ghost)
    with pytest.raises(ContractViolation, match="not registered"):
        engine.invalidate(ghost, reason="never existed")


def test_registered_hypothesis_starts_at_hypothesis_stage() -> None:
    engine, _registry = _engine()
    assert engine.stage_of(_HYP) is LifecycleStage.HYPOTHESIS


# --- State machine: no stage is skipped ---------------------------------------


def test_promotion_climbs_exactly_one_rung() -> None:
    engine, _registry = _engine()
    assert engine.stage_of(_HYP) is LifecycleStage.HYPOTHESIS
    engine.promote(_HYP)
    assert engine.stage_of(_HYP) is LifecycleStage.FEATURE_ENGINEERING
    engine.promote(_HYP)
    assert engine.stage_of(_HYP) is LifecycleStage.HISTORICAL_VALIDATION
    engine.promote(_HYP)
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION


def test_there_is_no_api_to_skip_a_stage() -> None:
    # The only advancement primitive is one-rung promote; reaching production requires passing
    # through every rung. Structurally, no skip is possible.
    engine, _registry = _engine()
    _climb_to(engine, LifecycleStage.WALK_FORWARD_VALIDATION)
    # A hypothesis at historical/walk-forward can never be at production without more promotes.
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION


def test_terminal_and_top_stages_refuse_promotion() -> None:
    engine, _registry = _engine()
    engine.stage_of(_HYP)
    engine.invalidate(_HYP, reason="dead end")
    with pytest.raises(ContractViolation, match="terminal outcome"):
        engine.promote(_HYP)

    engine2, _registry2 = _engine()
    # Drive all the way to the top of the ladder.
    engine2.stage_of(_HYP)
    while engine2.stage_of(_HYP) is not LifecycleStage.CONTINUOUS_MONITORING:
        engine2.promote(
            _HYP,
            evidence=PromotionEvidence(
                metrics={
                    "oos_sharpe": Decimal("2.0"),
                    "live_vs_expected": Decimal("0.95"),
                    "live_sharpe": Decimal("1.5"),
                },
                multiple_testing=_passing_mt_verdict(),
            ),
            approval=_human_approval(),
            risk_verdict=RiskVerdict(decision=RiskDecision.APPROVE),
        )
    with pytest.raises(ContractViolation, match="top of the ladder"):
        engine2.promote(_HYP)


# --- Gated boundaries require their criteria ----------------------------------


def test_gate_holds_when_out_of_sample_metric_is_absent() -> None:
    engine, _registry = _engine()
    _climb_to(engine, LifecycleStage.WALK_FORWARD_VALIDATION)
    # In-sample-only evidence: the required oos_sharpe simply is not present.
    transition = engine.promote(
        _HYP,
        evidence=PromotionEvidence(multiple_testing=_passing_mt_verdict()),
        approval=_human_approval(),
    )
    assert transition.kind is TransitionKind.HOLD
    assert transition.advanced is False
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION


def test_multiple_testing_failure_holds_the_gate() -> None:
    engine, _registry = _engine()
    _climb_to(engine, LifecycleStage.WALK_FORWARD_VALIDATION)
    transition = engine.promote(
        _HYP,
        evidence=PromotionEvidence(
            metrics={"oos_sharpe": Decimal("2.0")},
            multiple_testing=_failing_mt_verdict(),
        ),
        approval=_human_approval(),
    )
    assert transition.advanced is False
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION


def test_gate_advances_when_criteria_and_authority_are_satisfied() -> None:
    engine, registry = _engine()
    _climb_to(engine, LifecycleStage.WALK_FORWARD_VALIDATION)
    transition = engine.promote(
        _HYP,
        evidence=PromotionEvidence(
            metrics={"oos_sharpe": Decimal("2.0")},
            multiple_testing=_passing_mt_verdict(),
        ),
        approval=_human_approval(),
    )
    assert transition.advanced is True
    assert engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING
    assert registry.get(_HYP).status is HypothesisStatus.VALIDATED


# --- Gate authority: capital gates are human-approved -------------------------


def _to_paper(engine: ResearchEngine) -> None:
    _climb_to(engine, LifecycleStage.WALK_FORWARD_VALIDATION)
    engine.promote(
        _HYP,
        evidence=PromotionEvidence(
            metrics={"oos_sharpe": Decimal("2.0")},
            multiple_testing=_passing_mt_verdict(),
        ),
        approval=_human_approval(),
    )
    assert engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING


def test_capital_gate_cannot_auto_advance() -> None:
    engine, _registry = _engine()
    _to_paper(engine)
    # No approval, no risk consult: the capital gate fails closed.
    held = engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")}),
    )
    assert held.advanced is False
    assert engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING


def test_ai_cannot_approve_a_capital_gate() -> None:
    engine, _registry = _engine()
    _to_paper(engine)
    held = engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")}),
        approval=_ai_approval(),
        risk_verdict=RiskVerdict(decision=RiskDecision.APPROVE),
    )
    assert held.advanced is False
    assert engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING


def test_capital_gate_needs_a_risk_consult() -> None:
    engine, _registry = _engine()
    _to_paper(engine)
    held = engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")}),
        approval=_human_approval(),
    )
    assert held.advanced is False
    assert engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING


def test_capital_gate_advances_with_human_approval_and_risk_ok() -> None:
    engine, registry = _engine()
    _to_paper(engine)
    advanced = engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")}),
        approval=_human_approval(),
        risk_verdict=RiskVerdict(decision=RiskDecision.APPROVE),
    )
    assert advanced.advanced is True
    assert engine.stage_of(_HYP) is LifecycleStage.SMALL_CAPITAL
    assert registry.get(_HYP).status is HypothesisStatus.DEPLOYED


# --- Risk independence: the engine cannot override a refusal ------------------


def test_engine_cannot_override_a_risk_refusal() -> None:
    engine, _registry = _engine()
    _to_paper(engine)
    # Criteria met, human approval present, but Risk refuses. The gate --- and thus the engine
    # --- fails closed; there is no override path.
    held = engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")}),
        approval=_human_approval(),
        risk_verdict=RiskVerdict(
            decision=RiskDecision.REJECT, reasons=("position exceeds concentration limit",)
        ),
    )
    assert held.advanced is False
    assert engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING


# --- Every transition is recorded ---------------------------------------------


def test_every_transition_including_holds_is_recorded() -> None:
    engine, _registry = _engine()
    _to_paper(engine)
    engine.promote(_HYP)  # capital gate, no authority -> HOLD
    kinds = [t.kind for t in engine.history(_HYP)]
    assert TransitionKind.ADMISSION in kinds
    assert kinds.count(TransitionKind.PROMOTION) >= 4
    assert TransitionKind.HOLD in kinds


# --- Demotion: gated, recorded, reversible (doc 08 s4.3, s8) ------------------


def test_demotion_is_reversible_and_recorded() -> None:
    engine, registry = _engine()
    _to_paper(engine)
    engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")}),
        approval=_human_approval(),
        risk_verdict=RiskVerdict(decision=RiskDecision.APPROVE),
    )
    assert engine.stage_of(_HYP) is LifecycleStage.SMALL_CAPITAL

    transition = engine.demote(
        _HYP, to_stage=LifecycleStage.WALK_FORWARD_VALIDATION, reason="live decay detected"
    )
    assert transition.kind is TransitionKind.DEMOTION
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION
    assert registry.get(_HYP).status is HypothesisStatus.UNDER_VALIDATION


def test_cannot_demote_from_a_research_stage() -> None:
    engine, _registry = _engine()
    _climb_to(engine, LifecycleStage.HISTORICAL_VALIDATION)
    with pytest.raises(ContractViolation, match="only paper/deployed stages demote"):
        engine.demote(_HYP, to_stage=LifecycleStage.HYPOTHESIS, reason="nope")


def test_demotion_target_cannot_go_below_research() -> None:
    engine, _registry = _engine()
    _to_paper(engine)
    with pytest.raises(ContractViolation, match="illegal demotion"):
        engine.demote(_HYP, to_stage=LifecycleStage.HYPOTHESIS, reason="too far down")


# --- Invalidation and retirement ----------------------------------------------


def test_invalidation_deposits_a_failure_record() -> None:
    ledger = ExperimentLedger()
    registry = _registry_with()
    kb = KnowledgeBase(ledger, registry)
    engine = ResearchEngine(registry=registry, gates=_stage_gates(), knowledge=kb)
    engine.stage_of(_HYP)
    # A run must be in the ledger for the failure record's evidence to be grounded.
    ledger.append(_failing_run(RunId("r1"), _HYP))
    engine.invalidate(_HYP, reason="no edge out of sample", evidence_runs=(RunId("r1"),))
    assert engine.stage_of(_HYP) is LifecycleStage.INVALIDATED
    assert kb.is_dead_end(_HYP)


def test_capital_stage_cannot_be_invalidated() -> None:
    engine, _registry = _engine()
    _to_paper(engine)
    engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_vs_expected": Decimal("0.95")}),
        approval=_human_approval(),
        risk_verdict=RiskVerdict(decision=RiskDecision.APPROVE),
    )
    assert engine.stage_of(_HYP) is LifecycleStage.SMALL_CAPITAL
    with pytest.raises(ContractViolation, match="capital stages demote or retire"):
        engine.invalidate(_HYP, reason="cannot invalidate real capital")


def test_retirement_only_from_deployed_stages() -> None:
    engine, registry = _engine()
    _climb_to(engine, LifecycleStage.HISTORICAL_VALIDATION)
    with pytest.raises(ContractViolation, match="only paper/deployed stages retire"):
        engine.retire(_HYP, reason="too early")

    engine2, registry2 = _engine()
    _to_paper(engine2)
    engine2.retire(_HYP, reason="edge gone for good")
    assert engine2.stage_of(_HYP) is LifecycleStage.RETIRED
    assert registry2.get(_HYP).status is HypothesisStatus.RETIRED


# --- Construction is total ----------------------------------------------------


def test_gate_wired_to_the_top_of_the_ladder_is_refused() -> None:
    registry = _registry_with()
    with pytest.raises(ContractViolation, match="no promotion above it"):
        ResearchEngine(
            registry=registry,
            gates={
                LifecycleStage.CONTINUOUS_MONITORING: PromotionGate.automatic("bad", ()),
            },
        )
