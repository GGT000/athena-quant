"""Multiple-testing accounting tests (doc 08 §6, §11).

The invariants under test are doc 08 §11's multiple-testing mandates: the advancement bar
tightens as the recorded search breadth grows, and a best-of-N result cannot pass as a single
hypothesis. Breadth is measured from the registered record (registry lineage + ledger runs),
never assumed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from algroww.execution.broker import Fill, OrderSide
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
    RunConfiguration,
    RunOutputs,
    RunRecord,
)
from algroww.research.multiple_testing import (
    ExpectedMaxBar,
    MultipleTestingAccountant,
    NoAdjustment,
    SearchBreadth,
)

_SYM = Symbol("INFY")
_EPOCH = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)


def _hypothesis(hid: str, parent: str | None = None) -> HypothesisRecord:
    return HypothesisRecord(
        hypothesis_id=HypothesisId(hid),
        statement=f"claim {hid}",
        origin=HypothesisOrigin.RESEARCHER,
        parent_id=HypothesisId(parent) if parent else None,
    )


def _run(run_id: str, hypothesis_id: str) -> RunRecord:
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
        configuration=RunConfiguration(universe=(_SYM,)),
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
    )


def _manager_parts() -> tuple[HypothesisRegistry, ExperimentLedger]:
    return HypothesisRegistry(), ExperimentLedger()


# --- Search breadth measurement -----------------------------------------------


def test_breadth_counts_runs_across_the_whole_family() -> None:
    registry, ledger = _manager_parts()
    registry.register(_hypothesis("root"))
    registry.register(_hypothesis("child-a", parent="root"))
    registry.register(_hypothesis("child-b", parent="root"))
    registry.register(_hypothesis("grandchild", parent="child-a"))
    for idx, hid in enumerate(("root", "child-a", "child-a", "child-b", "grandchild")):
        ledger.append(_run(f"run-{idx}", hid))

    accountant = MultipleTestingAccountant(registry, ledger, NoAdjustment())
    # Measuring breadth from any family member gives the whole family's search.
    breadth = accountant.breadth(HypothesisId("grandchild"))
    assert breadth.family_root == HypothesisId("root")
    assert breadth.hypotheses_registered == 4
    assert breadth.hypotheses_tried == 4
    assert breadth.runs_tried == 5
    assert breadth.trials == 5


def test_breadth_from_any_member_is_the_same_family() -> None:
    registry, ledger = _manager_parts()
    registry.register(_hypothesis("root"))
    registry.register(_hypothesis("child", parent="root"))
    accountant = MultipleTestingAccountant(registry, ledger, NoAdjustment())
    assert accountant.breadth(HypothesisId("root")) == accountant.breadth(
        HypothesisId("child")
    )


def test_unrelated_family_does_not_inflate_breadth() -> None:
    registry, ledger = _manager_parts()
    registry.register(_hypothesis("root"))
    registry.register(_hypothesis("other-root"))
    for idx in range(10):
        ledger.append(_run(f"other-{idx}", "other-root"))
    ledger.append(_run("mine", "root"))
    accountant = MultipleTestingAccountant(registry, ledger, NoAdjustment())
    breadth = accountant.breadth(HypothesisId("root"))
    assert breadth.runs_tried == 1  # the sibling family's 10 runs are not counted


def test_untested_family_still_counts_as_one_trial() -> None:
    registry, ledger = _manager_parts()
    registry.register(_hypothesis("root"))
    accountant = MultipleTestingAccountant(registry, ledger, NoAdjustment())
    breadth = accountant.breadth(HypothesisId("root"))
    assert breadth.runs_tried == 0
    assert breadth.trials == 1  # a first, untested result is judged as a single hypothesis


# --- The adjustment tightens the bar ------------------------------------------


def test_bar_is_non_decreasing_in_trials() -> None:
    adjustment = ExpectedMaxBar(null_std=Decimal("0.3"))
    base = Decimal("1.0")
    bars = [adjustment.adjust(base, trials) for trials in (1, 2, 10, 100, 500)]
    assert bars[0] == base  # no penalty for a single hypothesis
    assert all(later >= earlier for earlier, later in zip(bars, bars[1:], strict=False))
    assert bars[-1] > base


def test_no_adjustment_is_the_identity() -> None:
    assert NoAdjustment().adjust(Decimal("1.0"), 500) == Decimal("1.0")


@pytest.mark.parametrize("adjustment", [NoAdjustment(), ExpectedMaxBar()])
def test_adjustments_reject_non_positive_trials(adjustment: object) -> None:
    with pytest.raises(ContractViolation, match="at least 1"):
        adjustment.adjust(Decimal("1.0"), 0)  # type: ignore[attr-defined]


# --- Best-of-N cannot pass as a single hypothesis -----------------------------


def test_best_of_n_that_passes_alone_fails_under_the_search() -> None:
    registry, ledger = _manager_parts()
    registry.register(_hypothesis("root"))
    # One lucky "best" result with a Sharpe of 1.5.
    lucky_score = Decimal("1.5")
    base_bar = Decimal("1.0")

    accountant = MultipleTestingAccountant(
        registry, ledger, ExpectedMaxBar(null_std=Decimal("0.5"))
    )
    # As a single hypothesis (one run), 1.5 clears the 1.0 bar.
    ledger.append(_run("run-0", "root"))
    single = accountant.evaluate(HypothesisId("root"), lucky_score, base_bar)
    assert single.passed

    # But if it was the best of 500 tried variants, the bar rises above 1.5.
    for idx in range(1, 500):
        ledger.append(_run(f"run-{idx}", "root"))
    searched = accountant.evaluate(HypothesisId("root"), lucky_score, base_bar)
    assert not searched.passed
    assert searched.required_bar > single.required_bar
    assert searched.breadth.runs_tried == 500


def test_verdict_records_the_adjustment_version_and_breadth() -> None:
    registry, ledger = _manager_parts()
    registry.register(_hypothesis("root"))
    ledger.append(_run("run-0", "root"))
    accountant = MultipleTestingAccountant(
        registry, ledger, ExpectedMaxBar(null_std=Decimal("0.5"))
    )
    verdict = accountant.evaluate(HypothesisId("root"), Decimal("2.0"), Decimal("1.0"))
    assert verdict.adjustment_version == "expected-max-of-n/0.5/1.0"
    assert verdict.breadth.trials == 1
    assert "cleared" in verdict.reason


# --- Value-object guards ------------------------------------------------------


def test_search_breadth_rejects_impossible_counts() -> None:
    with pytest.raises(ContractViolation, match="at least its root"):
        SearchBreadth(
            family_root=HypothesisId("root"),
            hypotheses_registered=0,
            hypotheses_tried=0,
            runs_tried=0,
        )
    with pytest.raises(ContractViolation, match="cannot exceed"):
        SearchBreadth(
            family_root=HypothesisId("root"),
            hypotheses_registered=1,
            hypotheses_tried=2,
            runs_tried=2,
        )
