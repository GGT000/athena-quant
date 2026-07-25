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

from algroww.execution.broker import Fill, OrderSide
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import (
    HypothesisId,
    RunId,
    StrategyId,
    Symbol,
)
from algroww.research.analytics import (
    AnalyticsEngine,
    EquityPoint,
    MetricId,
    MetricRegistry,
    MetricValue,
    RunSubstrate,
    TotalReturn,
)
from algroww.research.experiment import (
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
from algroww.research.knowledge import DeployedStrategyRecord, KnowledgeBase
from algroww.research.lifecycle import LifecycleStage, ResearchEngine
from algroww.research.live_surveillance import (
    DivergenceBuilder,
    LedgerLiveSubstrateResolver,
    LiveVsExpectedSurveillance,
    SkippedStrategy,
    SkipReason,
    SurveillanceCycle,
    SurveillanceCycleReport,
    SurveillanceOutcome,
    UnassessableExpectation,
)
from algroww.research.surveillance import (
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
    return _authorizing_run_for(_HYP, _RUN, outputs)


def _authorizing_run_for(
    hypothesis_id: HypothesisId, run_id: RunId, outputs: RunOutputs
) -> RunRecord:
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


# --- The outcome's review-iff-assessable invariant is enforced ----------------


def test_an_assessable_outcome_without_a_review_is_refused() -> None:
    harness = _Harness(expected=_outputs("100", "120"))
    healthy = harness.review(_declining_live("118"))
    assert isinstance(healthy.assessment, DivergenceObservation)
    # An assessable observation with no review is a contradiction and is rejected at construction.
    with pytest.raises(ContractViolation):
        SurveillanceOutcome(
            strategy_id=_STRAT,
            hypothesis_id=_HYP,
            assessment=healthy.assessment,
            review=None,
        )


def test_an_unassessable_outcome_carrying_a_review_is_refused() -> None:
    harness = _Harness(expected=_outputs("100", "120"))
    degraded = harness.review(_declining_live("112"))
    assert degraded.review is not None
    unassessable = UnassessableExpectation(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        side="expected",
        reason="no baseline",
    )
    # Pairing a real review with an unassessable expectation would conflate "healthy" with
    # "unmeasurable" downstream; it is rejected at construction.
    with pytest.raises(ContractViolation):
        SurveillanceOutcome(
            strategy_id=_STRAT,
            hypothesis_id=_HYP,
            assessment=unassessable,
            review=degraded.review,
        )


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
                    surveilled_metric=_TOTAL_RETURN,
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
        ).run(observed_at=_EPOCH)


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
    assert report.skipped == (
        SkippedStrategy(StrategyId("s-bravo"), SkipReason.NO_LIVE_DATA),
    )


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


def test_the_cycle_skips_a_strategy_no_longer_at_a_live_stage() -> None:
    # A strategy demoted out of the live band by an earlier pass must be skipped, not crash the
    # actor (which refuses to review a non-live hypothesis). The skip is named, not silent.
    harness = _MultiHarness(["s-alpha"])
    harness.engine.demote(
        HypothesisId("h-s-alpha"),
        to_stage=LifecycleStage.WALK_FORWARD_VALIDATION,
        reason="retired for the test",
    )
    report = harness.cycle(lambda _sid: _declining_live("112"))
    assert report.outcomes == ()
    assert report.skipped == (
        SkippedStrategy(StrategyId("s-alpha"), SkipReason.NOT_LIVE_STAGE),
    )


def test_the_cycle_skips_a_deployment_that_declares_no_metric() -> None:
    # A deployment with no surveilled_metric cannot be judged honestly -> a named skip, never a
    # silent pass on an assumed book-wide metric.
    harness = _MultiHarness([])
    hid = HypothesisId("h-unmetriced")
    run_id = RunId("run-unmetriced")
    harness.registry.register(
        HypothesisRecord(
            hypothesis_id=hid,
            statement="edge, metric not yet chosen",
            origin=HypothesisOrigin.RESEARCHER,
        )
    )
    harness.ledger.append(_authorizing_run_for(hid, run_id, _outputs("100", "120")))
    harness.engine.stage_of(hid)
    while harness.engine.stage_of(hid) is not LifecycleStage.PAPER_TRADING:
        harness.engine.promote(hid)
    harness.knowledge.record_deployment(
        DeployedStrategyRecord(
            strategy_id=StrategyId("s-unmetriced"),
            hypothesis_id=hid,
            authorizing_run_id=run_id,
            stage="paper_trading",
            deployed_at=_EPOCH,
            surveilled_metric=None,
        )
    )
    report = harness.cycle(lambda _sid: _declining_live("112"))
    assert report.outcomes == ()
    assert report.skipped == (
        SkippedStrategy(StrategyId("s-unmetriced"), SkipReason.NO_SURVEILLED_METRIC),
    )


# --- The concrete ledger-backed resolver (operational-layer wiring) -----------


def test_the_ledger_resolver_returns_a_recorded_live_runs_substrate() -> None:
    ledger = ExperimentLedger()
    run_id = RunId("live/s-alpha/2024-06")
    ledger.append(
        _authorizing_run_for(HypothesisId("h1"), run_id, _outputs("100", "110"))
    )
    resolver = LedgerLiveSubstrateResolver(
        ledger, {StrategyId("s-alpha"): run_id}
    )
    substrate = resolver(StrategyId("s-alpha"))
    assert substrate is not None
    assert len(substrate.equity_curve()) == 2


def test_the_ledger_resolver_returns_none_for_a_strategy_with_no_live_run() -> None:
    resolver = LedgerLiveSubstrateResolver(ExperimentLedger(), {})
    assert resolver(StrategyId("never-recorded")) is None


def test_the_ledger_resolver_drives_the_cycle_end_to_end() -> None:
    # The resolver, backed by a recorded live run, is a real LiveSubstrateResolver the cycle drives.
    harness = _MultiHarness(["s-alpha"])
    live_run = RunId("live/s-alpha")
    harness.ledger.append(
        _authorizing_run_for(HypothesisId("h-s-alpha"), live_run, _declining_live("112"))
    )
    resolver = LedgerLiveSubstrateResolver(
        harness.ledger, {StrategyId("s-alpha"): live_run}
    )
    report = harness.cycle(resolver)
    assert len(report.outcomes) == 1
    assert report.outcomes[0].review is not None
    assert report.outcomes[0].review.action is SurveillanceAction.DEMOTED


# --- The expected value is computed once and cached (doc 11 s5) ----------------


class _CountingBuilder(DivergenceBuilder):
    """A builder that counts how many times the expected side is computed."""

    def __init__(self, analytics: AnalyticsEngine) -> None:
        super().__init__(analytics)
        self.expected_calls = 0

    def expected_metric_value(self, metric_id: MetricId, expected: RunSubstrate) -> MetricValue:
        self.expected_calls += 1
        return super().expected_metric_value(metric_id, expected)


def test_the_expected_metric_is_computed_once_across_repeated_reviews() -> None:
    harness = _Harness(expected=_outputs("100", "120"))
    metric_registry = MetricRegistry()
    metric_registry.register(TotalReturn())
    builder = _CountingBuilder(AnalyticsEngine(metric_registry))
    producer = LiveVsExpectedSurveillance(
        knowledge=harness.knowledge,
        ledger=harness.ledger,
        builder=builder,
        surveillance=harness.actor,
    )
    for _ in range(3):
        producer.review_deployed(
            strategy_id=_STRAT,
            metric_id=_TOTAL_RETURN,
            live=_declining_live("118"),
            observed_at=_EPOCH,
        )
    # The immutable authorising run under a version-pinned metric is computed once, then reused.
    assert builder.expected_calls == 1
