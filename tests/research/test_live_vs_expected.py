"""Live-vs-Expected Surveillance producer tests (doc 01 §4.19).

The producer is the *coordinator*: it resolves a deployed strategy's authorising run from the
knowledge base, reads that run's substrate from the ledger as the validated expectation, builds
the divergence, and --- only when assessable --- feeds the Phase-2 decay actor. Under test: the
end-to-end signal->act wiring (a degraded live run drives the recorded, reversible demotion), the
honest unassessable path (no baseline -> no review, no demotion), and the guard that only
deployed strategies are surveilled. The producer signals; it never mutates the ledger itself.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from athena.execution.broker import Fill, OrderSide
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import (
    HypothesisId,
    RunId,
    StrategyId,
    Symbol,
)
from athena.research.analytics import (
    AnalyticsEngine,
    EquityPoint,
    MetricId,
    MetricRegistry,
    TotalReturn,
)
from athena.research.experiment import (
    CodeProvenance,
    DataProvenance,
    EnvironmentFingerprint,
    ExperimentLedger,
    HypothesisOrigin,
    HypothesisRecord,
    HypothesisRegistry,
    RunConfiguration,
    RunOutputs,
    RunRecord,
)
from athena.research.knowledge import DeployedStrategyRecord, KnowledgeBase
from athena.research.lifecycle import LifecycleStage, ResearchEngine
from athena.research.live_surveillance import (
    DivergenceBuilder,
    LiveVsExpectedSurveillance,
    SurveillanceCycle,
    SurveillanceCycleReport,
    SurveillanceOutcome,
    UnassessableExpectation,
)
from athena.research.surveillance import (
    DecayDetector,
    DecaySeverity,
    DecaySurveillance,
    DivergenceObservation,
    SurveillanceAction,
)

_HYP = HypothesisId("h1")
_STRAT = StrategyId("s1")
_RUN = RunId("run/authorizing")
_SYM = Symbol("INFY")
_EPOCH = datetime(2024, 6, 1, 15, 30, tzinfo=UTC)
_TOTAL_RETURN = MetricId(name="total_return", version="1.0")


def _point(day: int, value: str) -> EquityPoint:
    return EquityPoint(at=_EPOCH + timedelta(days=day), value=Decimal(value))


def _outputs(*values: str) -> RunOutputs:
    return RunOutputs(
        equity_points=tuple(_point(day, value) for day, value in enumerate(values)),
        fills_produced=(
            Fill(
                symbol=_SYM,
                side=OrderSide.BUY,
                quantity=1,
                price=Decimal(100),
                fill_time=_EPOCH,
            ),
        ),
    )


def _authorizing_run(outputs: RunOutputs) -> RunRecord:
    return RunRecord(
        run_id=_RUN,
        hypothesis_id=_HYP,
        data=DataProvenance(
            snapshot_id="snap/1",
            event_time_start=_EPOCH,
            event_time_end=_EPOCH,
            as_of=_EPOCH,
        ),
        code=CodeProvenance(component_versions={"engine": "1.0"}),
        configuration=RunConfiguration(universe=(_SYM,)),
        seeds={"numpy": 7},
        outputs=outputs,
        environment=EnvironmentFingerprint(dependencies={}, platform="test"),
    )


def _live(*values: str) -> RunOutputs:
    """A live substrate; count of points is the surveillance ``samples`` (persistence)."""
    return _outputs(*values)


class _Harness:
    """Fully-wired producer over a real ledger, knowledge base, engine, and decay actor."""

    def __init__(self, *, expected: RunOutputs) -> None:
        self.registry = HypothesisRegistry()
        self.registry.register(
            HypothesisRecord(
                hypothesis_id=_HYP,
                statement="momentum persists in Nifty midcaps",
                origin=HypothesisOrigin.RESEARCHER,
            )
        )
        self.ledger = ExperimentLedger()
        self.ledger.append(_authorizing_run(expected))

        # Drive the hypothesis up the ungated ladder into a live (paper) stage.
        self.engine = ResearchEngine(registry=self.registry)
        self.engine.stage_of(_HYP)
        while self.engine.stage_of(_HYP) is not LifecycleStage.PAPER_TRADING:
            self.engine.promote(_HYP)

        self.knowledge = KnowledgeBase(self.ledger, self.registry)
        self.knowledge.record_deployment(
            DeployedStrategyRecord(
                strategy_id=_STRAT,
                hypothesis_id=_HYP,
                authorizing_run_id=_RUN,
                stage="paper_trading",
                deployed_at=_EPOCH,
            )
        )
        registry = MetricRegistry()
        registry.register(TotalReturn())
        self.builder = DivergenceBuilder(AnalyticsEngine(registry))
        self.actor = DecaySurveillance(
            detector=DecayDetector(),
            engine=self.engine,
            knowledge=self.knowledge,
        )
        self.producer = LiveVsExpectedSurveillance(
            knowledge=self.knowledge,
            ledger=self.ledger,
            builder=self.builder,
            surveillance=self.actor,
        )

    def review(self, live: RunOutputs) -> SurveillanceOutcome:
        return self.producer.review_deployed(
            strategy_id=_STRAT,
            metric_id=_TOTAL_RETURN,
            live=live,
            observed_at=_EPOCH,
        )


def _declining_live(final: str, points: int = 21) -> RunOutputs:
    """A live curve of ``points`` observations ending at ``final`` (start 100)."""
    values = ["100"] * (points - 1) + [final]
    return _live(*values)


# --- End-to-end: signal drives the recorded demotion --------------------------


def test_a_healthy_live_run_is_certified_and_nothing_is_demoted() -> None:
    harness = _Harness(expected=_outputs("100", "120"))  # expected total return 20%
    # Live return 18% is within the 25% tolerance band -> a confirmed clean bill of health.
    outcome = harness.review(_declining_live("118"))
    assert outcome.is_assessable
    assert isinstance(outcome.assessment, DivergenceObservation)
    assert outcome.review is not None
    assert outcome.review.signal.severity is DecaySeverity.NONE
    assert outcome.review.action is SurveillanceAction.NONE
    assert harness.engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING


def test_a_degraded_live_run_signals_and_the_actor_demotes() -> None:
    harness = _Harness(expected=_outputs("100", "120"))  # expected total return 20%
    # Live return 12% -> 40% shortfall, past the mild band; 21 samples clears persistence.
    outcome = harness.review(_declining_live("112"))
    assert outcome.is_assessable
    assert outcome.review is not None
    assert outcome.review.signal.severity is DecaySeverity.DEGRADED
    assert outcome.review.action is SurveillanceAction.DEMOTED
    # The demotion flowed through the Research Engine: the strategy stepped one rung down.
    assert harness.engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION


def test_the_metric_version_travels_into_the_observation() -> None:
    harness = _Harness(expected=_outputs("100", "120"))
    outcome = harness.review(_declining_live("112"))
    assert isinstance(outcome.assessment, DivergenceObservation)
    assert outcome.assessment.metric == "total_return@1.0"


# --- Honest unassessable path -------------------------------------------------


def test_a_missing_validated_baseline_yields_no_review_and_no_demotion() -> None:
    # An authorising run with no equity curve -> total return unavailable on the expected side.
    harness = _Harness(expected=_outputs())
    outcome = harness.review(_declining_live("112"))
    assert not outcome.is_assessable
    assert isinstance(outcome.assessment, UnassessableExpectation)
    assert outcome.assessment.side == "expected"
    assert outcome.review is None
    # No demotion happened on unmeasurable evidence.
    assert harness.engine.stage_of(_HYP) is LifecycleStage.PAPER_TRADING


# --- Guards and invariants ----------------------------------------------------


def test_surveilling_a_strategy_without_a_deployment_is_refused() -> None:
    harness = _Harness(expected=_outputs("100", "120"))
    with pytest.raises(ContractViolation):
        harness.producer.review_deployed(
            strategy_id=StrategyId("never-deployed"),
            metric_id=_TOTAL_RETURN,
            live=_declining_live("112"),
            observed_at=_EPOCH,
        )


def test_the_producer_never_mutates_the_ledger() -> None:
    harness = _Harness(expected=_outputs("100", "120"))
    before = len(harness.ledger.all())
    harness.review(_declining_live("112"))
    assert len(harness.ledger.all()) == before


# --- The automated cycle over the deployed book -------------------------------


class _MultiHarness:
    """A knowledge base and producer over several deployed strategies, for cycle tests."""

    def __init__(self, strategy_ids: Sequence[str]) -> None:
        self.registry = HypothesisRegistry()
        self.ledger = ExperimentLedger()
        self.engine = ResearchEngine(registry=self.registry)
        self.knowledge = KnowledgeBase(self.ledger, self.registry)

        for sid in strategy_ids:
            hid = HypothesisId(f"h-{sid}")
            run_id = RunId(f"run-{sid}")
            self.registry.register(
                HypothesisRecord(
                    hypothesis_id=hid,
                    statement=f"edge for {sid}",
                    origin=HypothesisOrigin.RESEARCHER,
                )
            )
            self.ledger.append(
                RunRecord(
                    run_id=run_id,
                    hypothesis_id=hid,
                    data=DataProvenance(
                        snapshot_id="snap/1",
                        event_time_start=_EPOCH,
                        event_time_end=_EPOCH,
                        as_of=_EPOCH,
                    ),
                    code=CodeProvenance(component_versions={"engine": "1.0"}),
                    configuration=RunConfiguration(universe=(_SYM,)),
                    seeds={"numpy": 7},
                    outputs=_outputs("100", "120"),  # expected total return 20%
                    environment=EnvironmentFingerprint(dependencies={}, platform="test"),
                )
            )
            self.engine.stage_of(hid)
            while self.engine.stage_of(hid) is not LifecycleStage.PAPER_TRADING:
                self.engine.promote(hid)
            self.knowledge.record_deployment(
                DeployedStrategyRecord(
                    strategy_id=StrategyId(sid),
                    hypothesis_id=hid,
                    authorizing_run_id=run_id,
                    stage="paper_trading",
                    deployed_at=_EPOCH,
                )
            )

        registry = MetricRegistry()
        registry.register(TotalReturn())
        self.producer = LiveVsExpectedSurveillance(
            knowledge=self.knowledge,
            ledger=self.ledger,
            builder=DivergenceBuilder(AnalyticsEngine(registry)),
            surveillance=DecaySurveillance(
                detector=DecayDetector(),
                engine=self.engine,
                knowledge=self.knowledge,
            ),
        )

    def cycle(self, resolve_live: object) -> SurveillanceCycleReport:
        return SurveillanceCycle(
            knowledge=self.knowledge,
            producer=self.producer,
            resolve_live=resolve_live,  # type: ignore[arg-type]
        ).run(metric_id=_TOTAL_RETURN, observed_at=_EPOCH)


def test_the_cycle_surveils_every_deployed_strategy_in_id_order() -> None:
    # Deployed out of sorted order; the report must still come back sorted by strategy id.
    harness = _MultiHarness(["s-charlie", "s-alpha", "s-bravo"])
    report = harness.cycle(lambda _sid: _declining_live("118"))  # all healthy
    surveilled = [outcome.strategy_id.value for outcome in report.outcomes]
    assert surveilled == ["s-alpha", "s-bravo", "s-charlie"]
    assert report.skipped == ()


def test_the_cycle_skips_strategies_without_live_data_honestly() -> None:
    harness = _MultiHarness(["s-alpha", "s-bravo"])
    live_for = {StrategyId("s-alpha"): _declining_live("118")}
    report = harness.cycle(lambda sid: live_for.get(sid))
    assert [o.strategy_id.value for o in report.outcomes] == ["s-alpha"]
    assert report.skipped == (StrategyId("s-bravo"),)


def test_the_cycle_drives_the_actor_for_a_decayed_strategy() -> None:
    harness = _MultiHarness(["s-alpha"])
    report = harness.cycle(lambda _sid: _declining_live("112"))  # 40% shortfall -> degraded
    assert len(report.outcomes) == 1
    outcome = report.outcomes[0]
    assert outcome.review is not None
    assert outcome.review.action is SurveillanceAction.DEMOTED
    assert harness.engine.stage_of(HypothesisId("h-s-alpha")) is (
        LifecycleStage.WALK_FORWARD_VALIDATION
    )
