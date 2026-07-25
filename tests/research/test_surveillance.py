"""Decay detection and demotion tests (doc 08 s8, s11).

Doc 08 s11's decay/demotion category, made concrete: detected decay drives *gated, recorded,
reversible* demotion; an ambiguous signal errs cautious (surfaced for review, never an
auto-demotion and never a silent all-clear); and a severe case coordinates with the Risk
kill-switch. The detector itself is pure and is tested in isolation from the actor.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from algroww.domain.risk import KillSwitch
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId
from algroww.research.experiment import (
    ExperimentLedger,
    HypothesisOrigin,
    HypothesisRecord,
    HypothesisRegistry,
)
from algroww.research.knowledge import KnowledgeBase
from algroww.research.lifecycle import LifecycleStage, ResearchEngine, TransitionKind
from algroww.research.surveillance import (
    DecayDetector,
    DecayPolicy,
    DecaySeverity,
    DecaySurveillance,
    DivergenceObservation,
    SurveillanceAction,
)

_HYP = HypothesisId("h1")
_EPOCH = datetime(2024, 6, 1, tzinfo=UTC)


def _registry() -> HypothesisRegistry:
    registry = HypothesisRegistry()
    registry.register(
        HypothesisRecord(
            hypothesis_id=_HYP,
            statement="momentum persists in Nifty midcaps",
            origin=HypothesisOrigin.RESEARCHER,
        )
    )
    return registry


def _obs(
    *, expected: str, observed: str, samples: int = 60, metric: str = "sharpe"
) -> DivergenceObservation:
    return DivergenceObservation(
        hypothesis_id=_HYP,
        metric=metric,
        expected=Decimal(expected),
        observed=Decimal(observed),
        samples=samples,
        observed_at=_EPOCH,
    )


def _engine_at(stage: LifecycleStage, registry: HypothesisRegistry) -> ResearchEngine:
    """A registry-backed engine forced (via direct stage seeding) to a live stage."""
    engine = ResearchEngine(registry=registry)
    engine.stage_of(_HYP)  # admit at HYPOTHESIS
    # Drive up the ungated ladder to the requested live stage.
    while engine.stage_of(_HYP) is not stage:
        engine.promote(_HYP)
    return engine


# --- Detector: pure classification --------------------------------------------


def test_within_tolerance_is_healthy() -> None:
    detector = DecayDetector()
    signal = detector.assess(_obs(expected="1.0", observed="0.90"))
    assert signal.severity is DecaySeverity.NONE


def test_moderate_shortfall_is_degraded() -> None:
    detector = DecayDetector()
    # 40% shortfall: past the 25% mild band, below the 50% severe band.
    signal = detector.assess(_obs(expected="1.0", observed="0.60"))
    assert signal.severity is DecaySeverity.DEGRADED


def test_large_shortfall_is_severe() -> None:
    detector = DecayDetector()
    signal = detector.assess(_obs(expected="1.0", observed="0.20"))
    assert signal.severity is DecaySeverity.SEVERE


def test_too_few_samples_is_indeterminate_not_healthy() -> None:
    detector = DecayDetector()
    # Live looks fine, but only 3 samples: persistence is unconfirmed, so cautious.
    signal = detector.assess(_obs(expected="1.0", observed="0.95", samples=3))
    assert signal.severity is DecaySeverity.INDETERMINATE
    assert signal.shortfall is None


def test_non_positive_baseline_is_indeterminate() -> None:
    detector = DecayDetector()
    signal = detector.assess(_obs(expected="0", observed="-0.5"))
    assert signal.severity is DecaySeverity.INDETERMINATE


def test_detector_is_deterministic() -> None:
    detector = DecayDetector()
    obs = _obs(expected="1.0", observed="0.60")
    assert detector.assess(obs) == detector.assess(obs)


# --- Surveillance: acting on the signal ---------------------------------------


def test_healthy_signal_does_nothing() -> None:
    registry = _registry()
    engine = _engine_at(LifecycleStage.PRODUCTION, registry)
    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine)
    review = surveillance.review(_obs(expected="1.0", observed="0.95"))
    assert review.action is SurveillanceAction.NONE
    assert engine.stage_of(_HYP) is LifecycleStage.PRODUCTION


def test_indeterminate_is_flagged_never_auto_demoted() -> None:
    registry = _registry()
    engine = _engine_at(LifecycleStage.PRODUCTION, registry)
    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine)
    review = surveillance.review(_obs(expected="1.0", observed="0.30", samples=2))
    assert review.action is SurveillanceAction.FLAGGED_FOR_REVIEW
    assert review.transition is None
    # Cautious: no demotion happened.
    assert engine.stage_of(_HYP) is LifecycleStage.PRODUCTION


def test_degraded_demotes_exactly_one_rung_and_is_recorded() -> None:
    registry = _registry()
    engine = _engine_at(LifecycleStage.PRODUCTION, registry)
    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine)
    review = surveillance.review(_obs(expected="1.0", observed="0.60"))
    assert review.action is SurveillanceAction.DEMOTED
    assert engine.stage_of(_HYP) is LifecycleStage.SMALL_CAPITAL
    assert review.transition is not None
    assert review.transition.kind is TransitionKind.DEMOTION
    assert review.kill_switch_tripped is False


def test_demotion_is_reversible() -> None:
    from decimal import Decimal as _D

    from algroww.domain.risk import RiskDecision, RiskVerdict
    from algroww.research.gates import (
        Approval,
        ApprovalActor,
        ApprovalActorKind,
        MetricThreshold,
        PromotionEvidence,
        PromotionGate,
    )

    registry = _registry()
    # An engine whose small-capital -> production boundary is a capital gate.
    engine = ResearchEngine(
        registry=registry,
        gates={
            LifecycleStage.SMALL_CAPITAL: PromotionGate.capital(
                "small -> production", (MetricThreshold(metric="live_sharpe", minimum=_D("1.0")),)
            )
        },
    )
    engine.stage_of(_HYP)
    while engine.stage_of(_HYP) is not LifecycleStage.PRODUCTION:
        engine.promote(
            _HYP,
            evidence=PromotionEvidence(metrics={"live_sharpe": _D("2.0")}),
            approval=Approval(
                actor=ApprovalActor(kind=ApprovalActorKind.HUMAN, name="researcher"),
                approved_at=_EPOCH,
                note="ok",
            ),
            risk_verdict=RiskVerdict(decision=RiskDecision.APPROVE),
        )

    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine)
    surveillance.review(_obs(expected="1.0", observed="0.60"))
    assert engine.stage_of(_HYP) is LifecycleStage.SMALL_CAPITAL

    # Reversibility is real: a recovered strategy climbs back up through the same gate.
    engine.promote(
        _HYP,
        evidence=PromotionEvidence(metrics={"live_sharpe": _D("2.0")}),
        approval=Approval(
            actor=ApprovalActor(kind=ApprovalActorKind.HUMAN, name="researcher"),
            approved_at=_EPOCH,
            note="recovered",
        ),
        risk_verdict=RiskVerdict(decision=RiskDecision.APPROVE),
    )
    assert engine.stage_of(_HYP) is LifecycleStage.PRODUCTION


def test_severe_demotes_to_research_and_trips_kill_switch() -> None:
    registry = _registry()
    engine = _engine_at(LifecycleStage.PRODUCTION, registry)
    kill_switch = KillSwitch()
    surveillance = DecaySurveillance(
        detector=DecayDetector(), engine=engine, kill_switch=kill_switch
    )
    review = surveillance.review(_obs(expected="1.0", observed="0.10"))
    assert review.action is SurveillanceAction.HALTED
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION
    assert review.kill_switch_tripped is True
    assert kill_switch.is_tripped is True


def test_severe_without_kill_switch_still_demotes() -> None:
    registry = _registry()
    engine = _engine_at(LifecycleStage.SMALL_CAPITAL, registry)
    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine)
    review = surveillance.review(_obs(expected="1.0", observed="0.10"))
    assert review.action is SurveillanceAction.HALTED
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION
    assert review.kill_switch_tripped is False


def test_surveillance_refuses_a_non_live_strategy() -> None:
    registry = _registry()
    engine = ResearchEngine(registry=registry)
    engine.stage_of(_HYP)  # HYPOTHESIS, not live
    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine)
    with pytest.raises(ContractViolation, match="not a live stage"):
        surveillance.review(_obs(expected="1.0", observed="0.10"))


def test_confirmed_decay_deposits_knowledge() -> None:
    registry = _registry()
    engine = _engine_at(LifecycleStage.PRODUCTION, registry)
    kb = KnowledgeBase(ExperimentLedger(), registry)
    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine, knowledge=kb)
    surveillance.review(_obs(expected="1.0", observed="0.60"))
    observations = kb.observations_for(_HYP)
    assert len(observations) == 1
    assert observations[0].author == "monitoring"


def test_indeterminate_deposits_no_knowledge() -> None:
    registry = _registry()
    engine = _engine_at(LifecycleStage.PRODUCTION, registry)
    kb = KnowledgeBase(ExperimentLedger(), registry)
    surveillance = DecaySurveillance(detector=DecayDetector(), engine=engine, knowledge=kb)
    surveillance.review(_obs(expected="1.0", observed="0.30", samples=2))
    assert kb.observations_for(_HYP) == ()


def test_custom_policy_changes_the_boundaries() -> None:
    strict = DecayPolicy(
        mild_shortfall=Decimal("0.05"), severe_shortfall=Decimal("0.10"), min_samples=5
    )
    detector = DecayDetector(strict)
    # 8% shortfall is healthy under defaults but degraded under this strict policy.
    signal = detector.assess(_obs(expected="1.0", observed="0.92", samples=10))
    assert signal.severity is DecaySeverity.DEGRADED
