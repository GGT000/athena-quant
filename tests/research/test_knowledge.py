"""Knowledge Base tests (doc 07 §7, §9).

The invariants under test are doc 07 §7.3/§7.4: the curated layer never contradicts the
ledger (claims are grounded in ledger/registry entries at record time; a failed run cannot be
recorded as validated or authorise a deployment), failures are retained and always queryable
and never silently dropped, and the querying surface ("have we tried this?", lineage
traversal) answers only from what was actually recorded.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from algroww.execution.broker import Fill, OrderSide
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId, StrategyId, Symbol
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
from algroww.research.knowledge import (
    AuthorKind,
    DeployedStrategyRecord,
    FailureRecord,
    KnowledgeBase,
    KnowledgeLink,
    NodeKind,
    RelationshipKind,
    ResearchObservation,
    ResultInContext,
    ResultVerdict,
    Robustness,
)

_SYM = Symbol("INFY")
_OTHER = Symbol("TCS")
_EPOCH = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)


def _hypothesis(hid: str, parent: str | None = None) -> HypothesisRecord:
    return HypothesisRecord(
        hypothesis_id=HypothesisId(hid),
        statement=f"momentum works for {hid}",
        origin=HypothesisOrigin.RESEARCHER,
        parent_id=HypothesisId(parent) if parent else None,
    )


def _run(
    run_id: str,
    hypothesis_id: str,
    *,
    is_failure: bool = False,
    universe: tuple[Symbol, ...] = (_SYM,),
) -> RunRecord:
    return RunRecord(
        run_id=RunId(run_id),
        hypothesis_id=HypothesisId(hypothesis_id),
        data=DataProvenance(
            snapshot_id="snap/1",
            event_time_start=_EPOCH,
            event_time_end=_EPOCH,
            as_of=_EPOCH,
        ),
        code=CodeProvenance(component_versions={"engine": "1.0"}),
        configuration=RunConfiguration(universe=universe),
        seeds={"numpy": 7},
        outputs=RunOutputs(
            equity_points=(),
            orders=(),
            fills_produced=(
                Fill(
                    symbol=_SYM,
                    side=OrderSide.BUY,
                    quantity=1,
                    price=Decimal(100),
                    fill_time=_EPOCH,
                ),
            ),
            risk_verdicts=(),
        ),
        environment=EnvironmentFingerprint(dependencies={}, platform="test"),
        is_failure=is_failure,
    )


def _fixture() -> tuple[KnowledgeBase, ExperimentLedger, HypothesisRegistry]:
    ledger = ExperimentLedger()
    registry = HypothesisRegistry()
    return KnowledgeBase(ledger, registry), ledger, registry


# --- Ledger primacy: claims must be grounded ----------------------------------


def test_cannot_contextualise_a_run_absent_from_the_ledger() -> None:
    kb, _ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    with pytest.raises(ContractViolation, match="not in the ledger"):
        kb.record_result(
            ResultInContext(
                run_id=RunId("ghost"),
                hypothesis_id=HypothesisId("h1"),
                verdict=ResultVerdict.VALIDATED,
                robustness=Robustness.ROBUST,
                summary="looked great",
            )
        )


def test_a_failed_run_cannot_be_recorded_as_validated() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    ledger.append(_run("r1", "h1", is_failure=True))
    with pytest.raises(ContractViolation, match="contradict the ledger"):
        kb.record_result(
            ResultInContext(
                run_id=RunId("r1"),
                hypothesis_id=HypothesisId("h1"),
                verdict=ResultVerdict.VALIDATED,
                robustness=Robustness.UNKNOWN,
                summary="claiming success on a failed run",
            )
        )


def test_result_hypothesis_must_match_the_run() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    registry.register(_hypothesis("h2"))
    ledger.append(_run("r1", "h1"))
    with pytest.raises(ContractViolation, match="does not match"):
        kb.record_result(
            ResultInContext(
                run_id=RunId("r1"),
                hypothesis_id=HypothesisId("h2"),
                verdict=ResultVerdict.INVALIDATED,
                robustness=Robustness.UNKNOWN,
                summary="wrong hypothesis link",
            )
        )


def test_valid_result_in_context_is_recorded_and_queryable() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    ledger.append(_run("r1", "h1"))
    kb.record_result(
        ResultInContext(
            run_id=RunId("r1"),
            hypothesis_id=HypothesisId("h1"),
            verdict=ResultVerdict.INVALIDATED,
            robustness=Robustness.FRAGILE,
            summary="no edge out of sample",
        )
    )
    results = kb.results_for(HypothesisId("h1"))
    assert len(results) == 1
    assert results[0].verdict is ResultVerdict.INVALIDATED


# --- Failures are preserved, never dropped ------------------------------------


def test_failures_are_retained_and_queryable() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    ledger.append(_run("r1", "h1", is_failure=True))
    kb.record_failure(
        FailureRecord(
            hypothesis_id=HypothesisId("h1"),
            summary="decays in high-vol regimes",
            evidence_runs=(RunId("r1"),),
        )
    )
    assert kb.is_dead_end(HypothesisId("h1"))
    assert len(kb.failures()) == 1
    # There is no delete surface at all.
    assert not hasattr(kb, "delete_failure")


def test_failure_evidence_must_be_in_the_ledger() -> None:
    kb, _ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    with pytest.raises(ContractViolation, match="not in the ledger"):
        kb.record_failure(
            FailureRecord(
                hypothesis_id=HypothesisId("h1"),
                summary="claim without evidence",
                evidence_runs=(RunId("ghost"),),
            )
        )


# --- Observations -------------------------------------------------------------


def test_observations_attach_to_registered_hypotheses() -> None:
    kb, _ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    kb.record_observation(
        ResearchObservation(
            observation_id="obs-1",
            text="factor decays sharply in high-volatility regimes",
            author_kind=AuthorKind.RESEARCHER,
            author="quant",
            created_at=_EPOCH,
            subjects=(HypothesisId("h1"),),
        )
    )
    assert len(kb.observations_for(HypothesisId("h1"))) == 1


def test_observation_subject_must_be_registered() -> None:
    kb, _ledger, _registry = _fixture()
    with pytest.raises(ContractViolation, match="not a registered hypothesis"):
        kb.record_observation(
            ResearchObservation(
                observation_id="obs-1",
                text="note",
                author_kind=AuthorKind.AI,
                author="assistant",
                created_at=_EPOCH,
                subjects=(HypothesisId("ghost"),),
            )
        )


# --- Deployments --------------------------------------------------------------


def test_a_failed_run_cannot_authorise_a_deployment() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    ledger.append(_run("r1", "h1", is_failure=True))
    with pytest.raises(ContractViolation, match="cannot authorise a deployment"):
        kb.record_deployment(
            DeployedStrategyRecord(
                strategy_id=StrategyId("s1"),
                hypothesis_id=HypothesisId("h1"),
                authorizing_run_id=RunId("r1"),
                stage="paper",
                deployed_at=_EPOCH,
            )
        )


def test_valid_deployment_is_recorded() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    ledger.append(_run("r1", "h1"))
    kb.record_deployment(
        DeployedStrategyRecord(
            strategy_id=StrategyId("s1"),
            hypothesis_id=HypothesisId("h1"),
            authorizing_run_id=RunId("r1"),
            stage="paper",
            deployed_at=_EPOCH,
        )
    )
    assert len(kb.deployments()) == 1


# --- Relationships and lineage ------------------------------------------------


def test_links_require_existing_endpoints() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    ledger.append(_run("r1", "h1"))
    kb.link(
        KnowledgeLink(
            source_kind=NodeKind.HYPOTHESIS,
            source_id="h1",
            target_kind=NodeKind.RUN,
            target_id="r1",
            kind=RelationshipKind.TESTED_BY,
        )
    )
    assert len(kb.links_from(NodeKind.HYPOTHESIS, "h1")) == 1
    with pytest.raises(ContractViolation, match="not registered"):
        kb.link(
            KnowledgeLink(
                source_kind=NodeKind.HYPOTHESIS,
                source_id="ghost",
                target_kind=NodeKind.RUN,
                target_id="r1",
                kind=RelationshipKind.TESTED_BY,
            )
        )


def test_lineage_traverses_ancestors_and_descendants() -> None:
    kb, _ledger, registry = _fixture()
    registry.register(_hypothesis("root"))
    registry.register(_hypothesis("child", parent="root"))
    registry.register(_hypothesis("grandchild", parent="child"))
    lineage = kb.lineage_of(HypothesisId("child"))
    assert lineage.ancestors == (HypothesisId("root"),)
    assert lineage.descendants == (HypothesisId("grandchild"),)


# --- Have we tried this? ------------------------------------------------------


def test_have_we_tried_by_statement_and_universe() -> None:
    kb, ledger, registry = _fixture()
    registry.register(_hypothesis("h1"))
    registry.register(_hypothesis("h2"))
    ledger.append(_run("r1", "h1", universe=(_SYM, _OTHER)))
    ledger.append(_run("r2", "h2", universe=(_OTHER,)))

    by_statement = kb.have_we_tried(statement_contains="momentum")
    assert {r.hypothesis_id for r in by_statement} == {
        HypothesisId("h1"),
        HypothesisId("h2"),
    }
    # Only h1 was tested on a universe covering INFY.
    on_infy = kb.have_we_tried(universe=(_SYM,))
    assert {r.hypothesis_id for r in on_infy} == {HypothesisId("h1")}
    # Combined filter narrows further; a never-tried universe yields nothing.
    assert kb.have_we_tried(statement_contains="mean reversion") == ()
