"""Analytics tests (doc 11): versioned, read-only metrics over immutable substrate.

The invariants under test are the ones doc 11 §8 mandates: read-only over substrate,
versioned metrics (a value records its version; comparison refuses mismatches),
reproducible reports, tax/holding-duration-aware total return from recorded inputs,
cost attribution, and non-dependency. Metrics are exercised on hand-computable fixtures.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from algroww.execution.broker import Fill, OrderSide
from algroww.execution.costs import CostBreakdown, Segment, TaxTreatment
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol
from algroww.research.analytics import (
    AnalyticsEngine,
    AnnualizedVolatility,
    CostDrag,
    EquityPoint,
    FlatRateTaxModel,
    InMemorySubstrate,
    MaxDrawdown,
    MetricId,
    MetricRegistry,
    MetricValue,
    PostTaxRealizedReturn,
    PreTaxRealizedReturn,
    SharpeRatio,
    TotalCharges,
    TotalReturn,
    Turnover,
    compare,
    realized_lots,
)

_SYM = Symbol("INFY")
_EPOCH = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)


def _point(day: int, value: str) -> EquityPoint:
    return EquityPoint(at=_EPOCH + timedelta(days=day), value=Decimal(value))


def _fill(
    day: int,
    *,
    side: OrderSide,
    quantity: int,
    price: str,
    charges: Decimal = Decimal(0),
) -> Fill:
    return Fill(
        symbol=_SYM,
        side=side,
        quantity=quantity,
        price=Decimal(price),
        fill_time=_EPOCH + timedelta(days=day),
        charges=CostBreakdown(brokerage=charges),
    )


def _substrate(
    points: list[EquityPoint], fills: list[Fill] | None = None
) -> InMemorySubstrate:
    return InMemorySubstrate(points, fills or [])


# --- MetricId & MetricValue --------------------------------------------------
def test_metric_id_rejects_blank_parts() -> None:
    with pytest.raises(ContractViolation):
        MetricId(name=" ", version="1.0")
    with pytest.raises(ContractViolation):
        MetricId(name="x", version="")


def test_metric_value_available_and_unavailable() -> None:
    mid = MetricId(name="x", version="1.0")
    assert MetricValue.of(mid, Decimal("1")).is_available
    assert not MetricValue.unavailable(mid, "no data").is_available


def test_requiring_unavailable_value_fails_loudly() -> None:
    mid = MetricId(name="x", version="1.0")
    with pytest.raises(ContractViolation):
        MetricValue.unavailable(mid, "no data").require()


# --- Registry identity -------------------------------------------------------
def test_registry_is_idempotent_for_same_object() -> None:
    registry = MetricRegistry()
    metric = TotalReturn()
    registry.register(metric)
    registry.register(metric)
    assert metric.metric_id in registry


def test_registry_refuses_two_definitions_under_one_identity() -> None:
    registry = MetricRegistry()
    registry.register(TotalReturn())
    with pytest.raises(ContractViolation):
        registry.register(TotalReturn())  # distinct object, same id


def test_registry_get_unknown_is_fatal() -> None:
    registry = MetricRegistry()
    with pytest.raises(ContractViolation):
        registry.get(MetricId(name="missing", version="1.0"))


# --- Total return ------------------------------------------------------------
def test_total_return_is_final_over_initial() -> None:
    substrate = _substrate([_point(0, "100"), _point(1, "110")])
    value = TotalReturn().compute(substrate)
    assert value.require() == Decimal("0.1")
    # The value carries the version that produced it (provenance).
    assert value.metric_id == MetricId(name="total_return", version="1.0")


def test_total_return_unavailable_without_two_points() -> None:
    substrate = _substrate([_point(0, "100")])
    assert not TotalReturn().compute(substrate).is_available


# --- Max drawdown ------------------------------------------------------------
def test_max_drawdown_finds_worst_peak_to_trough() -> None:
    substrate = _substrate(
        [_point(0, "100"), _point(1, "120"), _point(2, "90"), _point(3, "150")]
    )
    # Peak 120 -> trough 90 => 0.25.
    assert MaxDrawdown().compute(substrate).require() == Decimal("0.25")


def test_max_drawdown_is_zero_for_monotonic_growth() -> None:
    substrate = _substrate([_point(0, "100"), _point(1, "110"), _point(2, "120")])
    assert MaxDrawdown().compute(substrate).require() == Decimal("0")


# --- Volatility & Sharpe -----------------------------------------------------
def test_volatility_of_constant_returns_is_zero() -> None:
    substrate = _substrate([_point(0, "100"), _point(1, "110"), _point(2, "121")])
    assert AnnualizedVolatility(periods_per_year=252).compute(substrate).require() == Decimal("0")


def test_volatility_encodes_annualization_in_its_identity() -> None:
    assert (
        AnnualizedVolatility(periods_per_year=252).metric_id
        != AnnualizedVolatility(periods_per_year=52).metric_id
    )


def test_volatility_rejects_non_positive_periods() -> None:
    with pytest.raises(ContractViolation):
        AnnualizedVolatility(periods_per_year=0)


def test_sharpe_unavailable_when_volatility_is_zero() -> None:
    substrate = _substrate([_point(0, "100"), _point(1, "110"), _point(2, "121")])
    assert not SharpeRatio(periods_per_year=252).compute(substrate).is_available


def test_sharpe_is_computed_for_varying_returns() -> None:
    substrate = _substrate([_point(0, "100"), _point(1, "110"), _point(2, "104.5")])
    assert SharpeRatio(periods_per_year=252).compute(substrate).is_available


# --- Cost & turnover ---------------------------------------------------------
def test_total_charges_sums_fill_costs() -> None:
    substrate = _substrate(
        [_point(0, "100"), _point(1, "100")],
        [
            _fill(0, side=OrderSide.BUY, quantity=10, price="10", charges=Decimal("5")),
            _fill(1, side=OrderSide.SELL, quantity=10, price="11", charges=Decimal("3")),
        ],
    )
    assert TotalCharges().compute(substrate).require() == Decimal("8")


def test_total_charges_is_zero_without_fills() -> None:
    substrate = _substrate([_point(0, "100"), _point(1, "100")])
    assert TotalCharges().compute(substrate).require() == Decimal("0")


def test_cost_drag_is_charges_over_initial_equity() -> None:
    substrate = _substrate(
        [_point(0, "1000"), _point(1, "1000")],
        [_fill(0, side=OrderSide.BUY, quantity=10, price="10", charges=Decimal("50"))],
    )
    assert CostDrag().compute(substrate).require() == Decimal("0.05")


def test_turnover_is_total_traded_notional() -> None:
    substrate = _substrate(
        [_point(0, "100"), _point(1, "100")],
        [
            _fill(0, side=OrderSide.BUY, quantity=10, price="10"),
            _fill(1, side=OrderSide.SELL, quantity=10, price="12"),
        ],
    )
    # 10*10 + 10*12 = 220.
    assert Turnover().compute(substrate).require() == Decimal("220")


# --- Realized-lot matching (FIFO) --------------------------------------------
def test_realized_lots_match_buys_to_sells_fifo() -> None:
    fills = [
        _fill(0, side=OrderSide.BUY, quantity=10, price="100"),
        _fill(400, side=OrderSide.SELL, quantity=10, price="150"),
    ]
    lots = realized_lots(fills)
    assert len(lots) == 1
    assert lots[0].gross_pnl == Decimal("500")  # (150-100)*10
    assert lots[0].holding_days == 400


def test_realized_lots_split_partial_sells() -> None:
    fills = [
        _fill(0, side=OrderSide.BUY, quantity=10, price="100"),
        _fill(1, side=OrderSide.BUY, quantity=10, price="120"),
        _fill(2, side=OrderSide.SELL, quantity=15, price="130"),
    ]
    lots = realized_lots(fills)
    # First 10 from the 100 lot, next 5 from the 120 lot.
    assert [lot.quantity for lot in lots] == [10, 5]
    assert lots[0].gross_pnl == Decimal("300")  # (130-100)*10
    assert lots[1].gross_pnl == Decimal("50")  # (130-120)*5


def test_realized_lots_ignore_open_positions() -> None:
    fills = [_fill(0, side=OrderSide.BUY, quantity=10, price="100")]
    assert realized_lots(fills) == []


def test_selling_more_than_bought_is_fatal() -> None:
    fills = [
        _fill(0, side=OrderSide.BUY, quantity=5, price="100"),
        _fill(1, side=OrderSide.SELL, quantity=10, price="120"),
    ]
    with pytest.raises(ContractViolation):
        realized_lots(fills)


# --- Tax-aware total return --------------------------------------------------
def test_pretax_realized_return_sums_gross_pnl() -> None:
    substrate = _substrate(
        [_point(0, "1000"), _point(1, "1000")],
        [
            _fill(0, side=OrderSide.BUY, quantity=10, price="100"),
            _fill(400, side=OrderSide.SELL, quantity=10, price="150"),
        ],
    )
    # 500 gross / 1000 initial = 0.5.
    assert PreTaxRealizedReturn().compute(substrate).require() == Decimal("0.5")


def test_posttax_return_applies_ltcg_for_long_holds() -> None:
    substrate = _substrate(
        [_point(0, "1000"), _point(1, "1000")],
        [
            _fill(0, side=OrderSide.BUY, quantity=10, price="100"),
            _fill(400, side=OrderSide.SELL, quantity=10, price="150"),  # held 400d -> LTCG
        ],
    )
    model = FlatRateTaxModel(ltcg_rate=Decimal("0.10"))
    # gross 500, tax 50, net 450 / 1000 = 0.45.
    assert PostTaxRealizedReturn(tax_model=model).compute(substrate).require() == Decimal("0.45")


def test_posttax_return_applies_stcg_for_short_holds() -> None:
    substrate = _substrate(
        [_point(0, "1000"), _point(1, "1000")],
        [
            _fill(0, side=OrderSide.BUY, quantity=10, price="100"),
            _fill(30, side=OrderSide.SELL, quantity=10, price="150"),  # held 30d -> STCG
        ],
    )
    model = FlatRateTaxModel(stcg_rate=Decimal("0.20"))
    # gross 500, tax 100, net 400 / 1000 = 0.4.
    assert PostTaxRealizedReturn(tax_model=model).compute(substrate).require() == Decimal("0.4")


def test_zero_tax_matches_pretax_return() -> None:
    substrate = _substrate(
        [_point(0, "1000"), _point(1, "1000")],
        [
            _fill(0, side=OrderSide.BUY, quantity=10, price="100"),
            _fill(400, side=OrderSide.SELL, quantity=10, price="150"),
        ],
    )
    zero = FlatRateTaxModel(ltcg_rate=Decimal(0), stcg_rate=Decimal(0), intraday_rate=Decimal(0))
    pretax = PreTaxRealizedReturn().compute(substrate).require()
    posttax = PostTaxRealizedReturn(tax_model=zero).compute(substrate).require()
    assert pretax == posttax


def test_tax_model_never_taxes_a_loss() -> None:
    model = FlatRateTaxModel()
    assert model.tax_for(TaxTreatment.STCG, Decimal("-100")) == Decimal(0)


def test_posttax_return_encodes_segment_in_identity() -> None:
    model = FlatRateTaxModel()
    assert (
        PostTaxRealizedReturn(tax_model=model, segment=Segment.DELIVERY).metric_id
        != PostTaxRealizedReturn(tax_model=model, segment=Segment.INTRADAY).metric_id
    )


# --- Engine, report, comparison ----------------------------------------------
def test_engine_report_is_reproducible() -> None:
    registry = MetricRegistry()
    registry.register(TotalReturn())
    registry.register(MaxDrawdown())
    engine = AnalyticsEngine(registry)
    substrate = _substrate([_point(0, "100"), _point(1, "120"), _point(2, "90")])
    ids = [TotalReturn().metric_id, MaxDrawdown().metric_id]
    first = engine.report(ids, substrate)
    second = engine.report(ids, substrate)
    assert first == second
    assert first.metric_versions() == {"total_return": "1.0", "max_drawdown": "1.0"}


def test_comparison_refuses_mismatched_versions() -> None:
    a = MetricValue.of(MetricId(name="total_return", version="1.0"), Decimal("0.1"))
    b = MetricValue.of(MetricId(name="total_return", version="2.0"), Decimal("0.2"))
    with pytest.raises(ContractViolation):
        compare(a, b)


def test_comparison_of_same_version_returns_difference() -> None:
    mid = MetricId(name="total_return", version="1.0")
    a = MetricValue.of(mid, Decimal("0.30"))
    b = MetricValue.of(mid, Decimal("0.10"))
    assert compare(a, b) == Decimal("0.20")


def test_comparison_refuses_unavailable_operand() -> None:
    mid = MetricId(name="total_return", version="1.0")
    a = MetricValue.of(mid, Decimal("0.30"))
    b = MetricValue.unavailable(mid, "no data")
    with pytest.raises(ContractViolation):
        compare(a, b)


# --- Read-only / substrate validation ----------------------------------------
def test_equity_point_rejects_naive_time() -> None:
    with pytest.raises(ContractViolation):
        EquityPoint(at=datetime(2024, 1, 1, 15, 30), value=Decimal("100"))  # noqa: DTZ001


def test_equity_point_rejects_negative_value() -> None:
    with pytest.raises(ContractViolation):
        EquityPoint(at=_EPOCH, value=Decimal("-1"))


def test_substrate_exposes_no_mutation_surface() -> None:
    # The read-only contract: a RunSubstrate offers only readers, never a writer.
    substrate = _substrate([_point(0, "100")])
    assert not hasattr(substrate, "append")
    assert not hasattr(substrate, "record")
