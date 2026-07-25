"""Experiment & Knowledge tests (doc 07): the invariants that make the record trustworthy.

Encodes doc 07 §11's mandated invariants as executable checks: record completeness
(complete-or-rejected), immutability/append-only, provenance-by-versioned-reference (no
mutable "latest"), reproducibility-key stability, hypothesis-gating, failure-preservation,
and the manager as the ledger's only writer that computes no metrics.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from algroww.execution.broker import Fill, Order, OrderSide
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId, Symbol
from algroww.research.analytics import EquityPoint, RunSubstrate, TotalReturn
from algroww.research.experiment import (
    RUN_RECORD_SCHEMA_VERSION,
    CodeProvenance,
    DataProvenance,
    EnvironmentFingerprint,
    ExperimentLedger,
    ExperimentManager,
    HypothesisOrigin,
    HypothesisRecord,
    HypothesisRegistry,
    HypothesisStatus,
    RunConfiguration,
    RunOutputs,
    RunRecord,
)

_SYM = Symbol("INFY")
_EPOCH = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)
_HYP = HypothesisId("hyp-momentum")


def _data(snapshot: str = "snap-2024-01") -> DataProvenance:
    return DataProvenance(
        snapshot_id=snapshot,
        event_time_start=_EPOCH,
        event_time_end=_EPOCH + timedelta(days=30),
        as_of=_EPOCH + timedelta(days=30),
    )


def _code(engine: str = "1.0") -> CodeProvenance:
    return CodeProvenance(component_versions={"engine": engine, "strategy": "2.1"})


def _outputs() -> RunOutputs:
    return RunOutputs(
        equity_points=[
            EquityPoint(at=_EPOCH, value=Decimal("1000")),
            EquityPoint(at=_EPOCH + timedelta(days=1), value=Decimal("1100")),
        ],
        orders=[Order(symbol=_SYM, side=OrderSide.BUY, quantity=10)],
        fills_produced=[
            Fill(
                symbol=_SYM,
                side=OrderSide.BUY,
                quantity=10,
                price=Decimal("100"),
                fill_time=_EPOCH,
            )
        ],
    )


def _record(
    run_id: str = "run-1",
    *,
    hypothesis: HypothesisId = _HYP,
    seeds: dict[str, int] | None = None,
    code: CodeProvenance | None = None,
    is_failure: bool = False,
    supersedes: RunId | None = None,
    parent_id: RunId | None = None,
) -> RunRecord:
    return RunRecord(
        run_id=RunId(run_id),
        hypothesis_id=hypothesis,
        data=_data(),
        code=code or _code(),
        configuration=RunConfiguration(universe=[_SYM]),
        seeds=seeds if seeds is not None else {"numpy": 42},
        outputs=_outputs(),
        environment=EnvironmentFingerprint(dependencies={"python": "3.12"}, platform="linux"),
        is_failure=is_failure,
        supersedes=supersedes,
        parent_id=parent_id,
    )


def _registry_with_hypothesis() -> HypothesisRegistry:
    registry = HypothesisRegistry()
    registry.register(
        HypothesisRecord(
            hypothesis_id=_HYP,
            statement="6-month momentum earns a premium net of costs",
            origin=HypothesisOrigin.RESEARCHER,
        )
    )
    return registry


def _manager() -> ExperimentManager:
    return ExperimentManager(ExperimentLedger(), _registry_with_hypothesis())


# --- Provenance validation (versioned reference, doc 07 §4.4) ----------------
def test_data_snapshot_may_not_be_a_mutable_latest_pointer() -> None:
    with pytest.raises(ContractViolation):
        _data(snapshot="latest")


def test_code_version_may_not_be_latest() -> None:
    with pytest.raises(ContractViolation):
        CodeProvenance(component_versions={"engine": "latest"})


def test_code_provenance_requires_at_least_one_component() -> None:
    with pytest.raises(ContractViolation):
        CodeProvenance(component_versions={})


def test_data_provenance_rejects_naive_time() -> None:
    with pytest.raises(ContractViolation):
        DataProvenance(
            snapshot_id="snap",
            event_time_start=datetime(2024, 1, 1),  # noqa: DTZ001
            event_time_end=_EPOCH,
            as_of=_EPOCH,
        )


def test_data_provenance_rejects_reversed_event_range() -> None:
    with pytest.raises(ContractViolation):
        DataProvenance(
            snapshot_id="snap",
            event_time_start=_EPOCH + timedelta(days=1),
            event_time_end=_EPOCH,
            as_of=_EPOCH,
        )


def test_configuration_requires_a_universe() -> None:
    with pytest.raises(ContractViolation):
        RunConfiguration(universe=[])


# --- Run record completeness & schema ----------------------------------------
def test_a_complete_record_carries_the_schema_version() -> None:
    record = _record()
    assert record.schema_version == RUN_RECORD_SCHEMA_VERSION


def test_run_outputs_conform_to_the_analytics_substrate() -> None:
    # The ledgered substrate is directly analyzable — no adapter.
    outputs = _outputs()
    assert isinstance(outputs, RunSubstrate)
    assert TotalReturn().compute(outputs).require() == Decimal("0.1")


# --- Reproducibility key (doc 07 §5) -----------------------------------------
def test_identical_inputs_share_a_reproduction_key() -> None:
    assert _record("run-a").reproduction_key == _record("run-b").reproduction_key


def test_changing_a_seed_changes_the_reproduction_key() -> None:
    assert _record(seeds={"numpy": 1}).reproduction_key != _record(
        seeds={"numpy": 2}
    ).reproduction_key


def test_changing_a_code_version_changes_the_reproduction_key() -> None:
    assert _record(code=_code("1.0")).reproduction_key != _record(
        code=_code("1.1")
    ).reproduction_key


# --- Ledger immutability & append-only (doc 07 §4.4) -------------------------
def test_ledger_refuses_to_overwrite_a_published_record() -> None:
    ledger = ExperimentLedger()
    ledger.append(_record("run-1"))
    with pytest.raises(ContractViolation):
        ledger.append(_record("run-1"))


def test_ledger_has_no_update_or_delete_surface() -> None:
    ledger = ExperimentLedger()
    assert not hasattr(ledger, "update")
    assert not hasattr(ledger, "delete")
    assert not hasattr(ledger, "remove")


def test_correction_supersedes_an_existing_record() -> None:
    ledger = ExperimentLedger()
    ledger.append(_record("run-1"))
    correction = _record("run-2", supersedes=RunId("run-1"))
    ledger.append(correction)
    assert ledger.corrections_of(RunId("run-1")) == (correction,)


def test_superseding_a_missing_record_is_fatal() -> None:
    ledger = ExperimentLedger()
    with pytest.raises(ContractViolation):
        ledger.append(_record("run-2", supersedes=RunId("ghost")))


def test_parent_run_must_exist() -> None:
    ledger = ExperimentLedger()
    with pytest.raises(ContractViolation):
        ledger.append(_record("run-2", parent_id=RunId("ghost")))


# --- Failure preservation (doc 07 §4.4, §10) ---------------------------------
def test_failed_runs_are_first_class_and_queryable() -> None:
    ledger = ExperimentLedger()
    ledger.append(_record("run-ok"))
    ledger.append(_record("run-bad", is_failure=True))
    assert [r.run_id for r in ledger.failures()] == [RunId("run-bad")]


# --- Hypothesis registry & lifecycle (doc 07 §6) -----------------------------
def test_hypothesis_statement_must_be_non_empty() -> None:
    with pytest.raises(ContractViolation):
        HypothesisRecord(hypothesis_id=_HYP, statement="  ", origin=HypothesisOrigin.AI)


def test_registry_refuses_duplicate_registration() -> None:
    registry = _registry_with_hypothesis()
    with pytest.raises(ContractViolation):
        registry.register(
            HypothesisRecord(hypothesis_id=_HYP, statement="dup", origin=HypothesisOrigin.AI)
        )


def test_derived_hypothesis_needs_a_registered_parent() -> None:
    registry = _registry_with_hypothesis()
    with pytest.raises(ContractViolation):
        registry.register(
            HypothesisRecord(
                hypothesis_id=HypothesisId("hyp-child"),
                statement="derived",
                origin=HypothesisOrigin.OBSERVATION,
                parent_id=HypothesisId("ghost"),
            )
        )


def test_registry_descendants_are_the_transitive_closure() -> None:
    # root -> child_a -> grandchild; root -> child_b; plus an unrelated root.
    registry = _registry_with_hypothesis()
    for hid, parent in [
        ("hyp-child-a", _HYP.value),
        ("hyp-child-b", _HYP.value),
        ("hyp-grandchild", "hyp-child-a"),
    ]:
        registry.register(
            HypothesisRecord(
                hypothesis_id=HypothesisId(hid),
                statement=f"derived {hid}",
                origin=HypothesisOrigin.OBSERVATION,
                parent_id=HypothesisId(parent),
            )
        )
    registry.register(
        HypothesisRecord(
            hypothesis_id=HypothesisId("hyp-unrelated"),
            statement="a separate lineage",
            origin=HypothesisOrigin.RESEARCHER,
        )
    )

    # Transitive, sorted, excludes the root and the unrelated lineage.
    assert registry.descendants(_HYP) == (
        HypothesisId("hyp-child-a"),
        HypothesisId("hyp-child-b"),
        HypothesisId("hyp-grandchild"),
    )
    # A leaf has no descendants; an intermediate node returns only what is below it.
    assert registry.descendants(HypothesisId("hyp-grandchild")) == ()
    assert registry.descendants(HypothesisId("hyp-child-a")) == (
        HypothesisId("hyp-grandchild"),
    )


def test_legal_status_transition_is_recorded() -> None:
    registry = _registry_with_hypothesis()
    registry.set_status(_HYP, HypothesisStatus.UNDER_VALIDATION)
    updated = registry.set_status(_HYP, HypothesisStatus.VALIDATED)
    assert updated.status is HypothesisStatus.VALIDATED


def test_illegal_status_transition_is_refused() -> None:
    registry = _registry_with_hypothesis()
    # PROPOSED cannot jump straight to DEPLOYED.
    with pytest.raises(ContractViolation):
        registry.set_status(_HYP, HypothesisStatus.DEPLOYED)


def test_terminal_status_cannot_be_left() -> None:
    registry = _registry_with_hypothesis()
    registry.set_status(_HYP, HypothesisStatus.INVALIDATED)
    with pytest.raises(ContractViolation):
        registry.set_status(_HYP, HypothesisStatus.UNDER_VALIDATION)


def test_reversible_demotion_transitions_are_legal() -> None:
    # doc 08 s4.3: the lifecycle is not a one-way ratchet. A validated idea can return to
    # research and a deployed idea can have capital withdrawn, but the terminal outcomes stay
    # terminal.
    registry = _registry_with_hypothesis()
    registry.set_status(_HYP, HypothesisStatus.UNDER_VALIDATION)
    registry.set_status(_HYP, HypothesisStatus.VALIDATED)
    # validated -> back to research
    assert registry.set_status(_HYP, HypothesisStatus.UNDER_VALIDATION).status is (
        HypothesisStatus.UNDER_VALIDATION
    )
    registry.set_status(_HYP, HypothesisStatus.VALIDATED)
    registry.set_status(_HYP, HypothesisStatus.DEPLOYED)
    # deployed -> capital withdrawn back to validated
    assert registry.set_status(_HYP, HypothesisStatus.VALIDATED).status is (
        HypothesisStatus.VALIDATED
    )
    registry.set_status(_HYP, HypothesisStatus.DEPLOYED)
    # deployed -> returned to research
    assert registry.set_status(_HYP, HypothesisStatus.UNDER_VALIDATION).status is (
        HypothesisStatus.UNDER_VALIDATION
    )


def test_deployed_cannot_be_invalidated_only_demoted_or_retired() -> None:
    # A strategy that traded real capital is never retroactively "never true": DEPLOYED has no
    # edge to INVALIDATED (it demotes or retires instead).
    registry = _registry_with_hypothesis()
    registry.set_status(_HYP, HypothesisStatus.UNDER_VALIDATION)
    registry.set_status(_HYP, HypothesisStatus.VALIDATED)
    registry.set_status(_HYP, HypothesisStatus.DEPLOYED)
    with pytest.raises(ContractViolation):
        registry.set_status(_HYP, HypothesisStatus.INVALIDATED)


# --- Manager: only writer, hypothesis gating, comparison (doc 07 §3, §6.4, §9)
def test_manager_records_a_run_against_a_registered_hypothesis() -> None:
    manager = _manager()
    manager.record_run(_record("run-1"))
    assert manager.get_run(RunId("run-1")).run_id == RunId("run-1")


def test_manager_refuses_an_unregistered_hypothesis() -> None:
    manager = _manager()
    with pytest.raises(ContractViolation):
        manager.record_run(_record("run-1", hypothesis=HypothesisId("unregistered")))


def test_manager_lists_runs_for_a_hypothesis() -> None:
    manager = _manager()
    manager.record_run(_record("run-1"))
    manager.record_run(_record("run-2"))
    assert len(manager.runs_for_hypothesis(_HYP)) == 2


def test_manager_supplies_substrate_for_comparison_without_computing_metrics() -> None:
    manager = _manager()
    manager.record_run(_record("run-1"))
    manager.record_run(_record("run-2"))
    substrates = manager.compare([RunId("run-1"), RunId("run-2")])
    # It hands back substrate; Analytics computes the metric.
    assert [TotalReturn().compute(s).require() for s in substrates] == [
        Decimal("0.1"),
        Decimal("0.1"),
    ]
    assert not hasattr(manager, "sharpe")
    assert not hasattr(manager, "compute_metric")
