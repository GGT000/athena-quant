"""Phase 5 end-to-end integration: the surveillance loop composes with real objects.

This pins the cross-seam wiring the individual slice tests exercise in isolation: a live episode
is *recorded* into the ledger (Slice D), a strategy is *deployed* against a validated expectation
run (knowledge base), and the automated *cycle* (Slice C) drives the *producer* (Slice B) --- which
builds the divergence (Slice A) --- into the Phase-2 decay actor, demoting a genuinely decayed
strategy. Every object here is the real one; the only injected seam is the live-substrate resolver
(the documented app-layer wiring point, ADR-0007), and it is backed by a run the recorder itself
produced. If any of the Phase-5 contracts had drifted, this test could not be assembled.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from algroww.domain.equity import EquityPoint
from algroww.execution.broker import Fill, OrderSide
from algroww.foundation.core.identifiers import HypothesisId, RunId, StrategyId, Symbol
from algroww.research.analytics import (
    AnalyticsEngine,
    MetricId,
    MetricRegistry,
    TotalReturn,
)
from algroww.research.experiment import (
    DataProvenance,
    EnvironmentFingerprint,
    ExperimentLedger,
    ExperimentManager,
    HypothesisOrigin,
    HypothesisRecord,
    HypothesisRegistry,
    RunConfiguration,
)
from algroww.research.knowledge import DeployedStrategyRecord, KnowledgeBase
from algroww.research.lifecycle import LifecycleStage, ResearchEngine
from algroww.research.live_recording import LiveRunRecorder
from algroww.research.live_surveillance import (
    DivergenceBuilder,
    LedgerLiveSubstrateResolver,
    LiveVsExpectedSurveillance,
    SurveillanceCycle,
)
from algroww.research.surveillance import (
    DecayDetector,
    DecaySeverity,
    DecaySurveillance,
    SurveillanceAction,
)

_HYP = HypothesisId("h-momentum")
_STRAT = StrategyId("s-momentum")
_EXPECTED_RUN = RunId("validation/walk-forward")
_LIVE_RUN = RunId("live/2024-06")
_SYM = Symbol("INFY")
_EPOCH = datetime(2024, 6, 1, 15, 30, tzinfo=UTC)
_TOTAL_RETURN = MetricId(name="total_return", version="1.0")


class _Session:
    """A completed live session's substrate (the shape LiveRuntime exposes)."""

    def __init__(self, *values: str) -> None:
        self._equity = tuple(
            EquityPoint(at=_EPOCH + timedelta(days=day), value=Decimal(value))
            for day, value in enumerate(values)
        )

    @property
    def equity_points(self) -> tuple[EquityPoint, ...]:
        return self._equity

    @property
    def fills(self) -> tuple[Fill, ...]:
        return (
            Fill(
                symbol=_SYM,
                side=OrderSide.BUY,
                quantity=1,
                price=Decimal(100),
                fill_time=_EPOCH,
            ),
        )


class _MultiPortfolio:
    @property
    def allocation_version(self) -> str:
        return "equal-weight@1.0"


class _SimBroker:
    @property
    def cost_model_version(self) -> str:
        return "nse-delivery@1.0"

    @property
    def slippage_version(self) -> str:
        return "fixed-bps@1.0"


def _provenance(snapshot: str) -> DataProvenance:
    return DataProvenance(
        snapshot_id=snapshot,
        event_time_start=_EPOCH,
        event_time_end=_EPOCH + timedelta(days=30),
        as_of=_EPOCH + timedelta(days=30),
    )


def test_the_full_phase5_loop_records_deploys_surveils_and_demotes() -> None:
    registry = HypothesisRegistry()
    registry.register(
        HypothesisRecord(
            hypothesis_id=_HYP,
            statement="momentum persists in Nifty midcaps",
            origin=HypothesisOrigin.RESEARCHER,
        )
    )
    ledger = ExperimentLedger()
    manager = ExperimentManager(ledger, registry)
    recorder = LiveRunRecorder(manager)

    # 1. Record the validated-expectation run (20% return) via the recorder itself.
    recorder.record(
        run_id=_EXPECTED_RUN,
        hypothesis_id=_HYP,
        source=_Session("100", "120"),
        portfolio=_MultiPortfolio(),
        broker=_SimBroker(),
        component_versions={"engine": "1.0", "strategy": "momentum@1.0", "risk": "1.0"},
        data=_provenance("snap/validation"),
        configuration=RunConfiguration(universe=(_SYM,)),
        environment=EnvironmentFingerprint(dependencies={}, platform="test"),
    )

    # 2. Record a genuinely decayed live episode (12% return over 21 marked-to-market points).
    recorder.record(
        run_id=_LIVE_RUN,
        hypothesis_id=_HYP,
        source=_Session(*(["100"] * 20 + ["112"])),
        portfolio=_MultiPortfolio(),
        broker=_SimBroker(),
        component_versions={"engine": "1.0", "strategy": "momentum@1.0", "risk": "1.0"},
        data=_provenance("live/nse/2024-06"),
        configuration=RunConfiguration(universe=(_SYM,)),
        environment=EnvironmentFingerprint(dependencies={}, platform="test"),
    )

    # 3. Deploy the strategy against the validation run and drive it to a live stage.
    engine = ResearchEngine(registry=registry)
    engine.stage_of(_HYP)
    while engine.stage_of(_HYP) is not LifecycleStage.PAPER_TRADING:
        engine.promote(_HYP)
    knowledge = KnowledgeBase(ledger, registry)
    knowledge.record_deployment(
        DeployedStrategyRecord(
            strategy_id=_STRAT,
            hypothesis_id=_HYP,
            authorizing_run_id=_EXPECTED_RUN,
            stage="paper_trading",
            deployed_at=_EPOCH,
            surveilled_metric=_TOTAL_RETURN,
        )
    )

    # 4. Assemble the loop and run the automated cycle. The resolver is the shipped, concrete
    #    ledger-backed one, mapping the strategy to the live run the recorder itself produced --
    #    the operational-layer wiring point, exercised, not stubbed.
    metric_registry = MetricRegistry()
    metric_registry.register(TotalReturn())
    producer = LiveVsExpectedSurveillance(
        knowledge=knowledge,
        ledger=ledger,
        builder=DivergenceBuilder(AnalyticsEngine(metric_registry)),
        surveillance=DecaySurveillance(
            detector=DecayDetector(), engine=engine, knowledge=knowledge
        ),
    )
    resolve_live = LedgerLiveSubstrateResolver(ledger, {_STRAT: _LIVE_RUN})

    report = SurveillanceCycle(
        knowledge=knowledge, producer=producer, resolve_live=resolve_live
    ).run(observed_at=_EPOCH + timedelta(days=30))

    # The loop measured a 40% shortfall (20% expected vs 12% live) over 21 samples -> degraded,
    # and the actor drove the recorded, reversible demotion one rung down the ladder.
    assert len(report.outcomes) == 1
    outcome = report.outcomes[0]
    assert outcome.review is not None
    assert outcome.review.signal.severity is DecaySeverity.DEGRADED
    assert outcome.review.action is SurveillanceAction.DEMOTED
    assert engine.stage_of(_HYP) is LifecycleStage.WALK_FORWARD_VALIDATION

    # The decay was deposited as durable knowledge, naming the metric version it was judged on.
    observations = knowledge.observations_for(_HYP)
    assert any("total_return@1.0" in obs.text for obs in observations)
