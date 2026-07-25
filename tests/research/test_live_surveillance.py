"""Live-vs-expected divergence builder tests (doc 01 §4.19, doc 11 §5, §7).

The builder is the *pure comparison* half of Live-vs-Expected Surveillance. Under test: it
computes the same metric version over both substrates and assembles a higher-is-better
``DivergenceObservation``; the persistence ``samples`` is the real live observation count; and an
unavailable metric on either side yields an explicit ``UnassessableExpectation`` --- never a
fabricated observation that would read as a clean bill of health.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId
from algroww.research.analytics import (
    AnalyticsEngine,
    EquityPoint,
    InMemorySubstrate,
    MetricId,
    MetricRegistry,
    MetricValue,
    TotalReturn,
)
from algroww.research.live_surveillance import (
    DivergenceBuilder,
    UnassessableExpectation,
)
from algroww.research.surveillance import DivergenceObservation

_HYP = HypothesisId("h1")
_EPOCH = datetime(2024, 6, 1, 15, 30, tzinfo=UTC)
_TOTAL_RETURN = MetricId(name="total_return", version="1.0")


def _point(day: int, value: str) -> EquityPoint:
    return EquityPoint(at=_EPOCH + timedelta(days=day), value=Decimal(value))


def _substrate(*values: str) -> InMemorySubstrate:
    return InMemorySubstrate(
        equity_curve=[_point(day, value) for day, value in enumerate(values)],
        fills=(),
    )


def _builder() -> DivergenceBuilder:
    registry = MetricRegistry()
    registry.register(TotalReturn())
    return DivergenceBuilder(AnalyticsEngine(registry))


# --- Assessable comparisons ---------------------------------------------------


def test_builds_a_higher_is_better_observation_from_both_substrates() -> None:
    # expected total return 20%; live total return 8% -> a real shortfall the detector can judge.
    assessment = _builder().build(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        live=_substrate("100", "108"),
        expected=_substrate("100", "120"),
        observed_at=_EPOCH,
    )
    assert isinstance(assessment, DivergenceObservation)
    assert assessment.hypothesis_id == _HYP
    assert assessment.expected == Decimal("0.20")
    assert assessment.observed == Decimal("0.08")
    assert assessment.observed_at == _EPOCH


def test_the_observation_metric_label_names_the_version() -> None:
    assessment = _builder().build(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        live=_substrate("100", "108"),
        expected=_substrate("100", "120"),
        observed_at=_EPOCH,
    )
    assert isinstance(assessment, DivergenceObservation)
    # The deposited knowledge must name which metric *version* produced the numbers (doc 11 §5).
    assert assessment.metric == "total_return@1.0"


def test_samples_is_the_count_of_live_observations() -> None:
    assessment = _builder().build(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        live=_substrate("100", "101", "102", "103"),
        expected=_substrate("100", "120"),
        observed_at=_EPOCH,
    )
    assert isinstance(assessment, DivergenceObservation)
    # Persistence is the real number of live marked-to-market points, not the expected side's.
    assert assessment.samples == 4


# --- Honest unavailability ----------------------------------------------------


def test_unavailable_expected_is_surfaced_not_fabricated() -> None:
    # A single-point expected curve makes total return unavailable -> no baseline to judge against.
    assessment = _builder().build(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        live=_substrate("100", "108"),
        expected=_substrate("100"),
        observed_at=_EPOCH,
    )
    assert isinstance(assessment, UnassessableExpectation)
    assert assessment.side == "expected"
    assert assessment.metric_id == _TOTAL_RETURN


def test_unavailable_live_is_surfaced_not_fabricated() -> None:
    assessment = _builder().build(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        live=_substrate("100"),
        expected=_substrate("100", "120"),
        observed_at=_EPOCH,
    )
    assert isinstance(assessment, UnassessableExpectation)
    assert assessment.side == "live"


def test_the_expected_baseline_gap_is_reported_first() -> None:
    # When neither side is measurable, the missing *validated expectation* is the deeper gap.
    assessment = _builder().build(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        live=_substrate("100"),
        expected=_substrate("100"),
        observed_at=_EPOCH,
    )
    assert isinstance(assessment, UnassessableExpectation)
    assert assessment.side == "expected"


def test_the_expected_metric_may_be_supplied_precomputed() -> None:
    # The cached fast-path: an expected MetricValue computed once and passed back in yields the
    # same observation as computing it from the substrate.
    builder = _builder()
    expected_value = builder.expected_metric_value(_TOTAL_RETURN, _substrate("100", "120"))
    assessment = builder.build(
        hypothesis_id=_HYP,
        metric_id=_TOTAL_RETURN,
        live=_substrate("100", "108"),
        observed_at=_EPOCH,
        expected_value=expected_value,
    )
    assert isinstance(assessment, DivergenceObservation)
    assert assessment.expected == Decimal("0.20")
    assert assessment.observed == Decimal("0.08")


def test_a_precomputed_value_must_carry_the_requested_metric_id() -> None:
    # Version parity is preserved on the cached path: a value computed under another metric id is
    # refused, so the two operands can never silently be different versions.
    builder = _builder()
    other = MetricId(name="total_return", version="2.0")
    wrong = MetricValue.of(other, Decimal("0.20"))
    with pytest.raises(ContractViolation):
        builder.build(
            hypothesis_id=_HYP,
            metric_id=_TOTAL_RETURN,
            live=_substrate("100", "108"),
            observed_at=_EPOCH,
            expected_value=wrong,
        )


def test_build_requires_exactly_one_expectation_source() -> None:
    builder = _builder()
    # Neither expected substrate nor precomputed value -> misuse.
    with pytest.raises(ContractViolation):
        builder.build(
            hypothesis_id=_HYP,
            metric_id=_TOTAL_RETURN,
            live=_substrate("100", "108"),
            observed_at=_EPOCH,
        )
    # Both at once -> also a misuse (which is authoritative?).
    with pytest.raises(ContractViolation):
        builder.build(
            hypothesis_id=_HYP,
            metric_id=_TOTAL_RETURN,
            live=_substrate("100", "108"),
            observed_at=_EPOCH,
            expected=_substrate("100", "120"),
            expected_value=MetricValue.of(_TOTAL_RETURN, Decimal("0.20")),
        )


# --- The unassessable value type validates itself -----------------------------


def test_unassessable_rejects_an_unknown_side() -> None:
    with pytest.raises(ContractViolation):
        UnassessableExpectation(
            hypothesis_id=_HYP, metric_id=_TOTAL_RETURN, side="both", reason="x"
        )


def test_unassessable_requires_a_reason() -> None:
    with pytest.raises(ContractViolation):
        UnassessableExpectation(
            hypothesis_id=_HYP, metric_id=_TOTAL_RETURN, side="live", reason="  "
        )
