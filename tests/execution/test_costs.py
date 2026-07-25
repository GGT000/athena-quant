"""Cost, tax, and slippage model tests (doc 03 §8).

Golden tests on fixed fixtures: statutory charges are applied correctly by segment
and side, GST composes over the right base, the frictionless models are genuinely
free, slippage always works against the trade, and holding-duration classification
is exact at the boundary.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from algroww.execution.costs import (
    DEFAULT_CHARGE_SCHEDULE,
    CostBreakdown,
    FixedBpsSlippage,
    NoSlippage,
    Segment,
    SegmentCharges,
    StatutoryChargeSchedule,
    StatutoryCostModel,
    TaxTreatment,
    ZeroCostModel,
    classify_gain,
)
from algroww.execution.primitives import OrderSide
from algroww.foundation.core.errors import ContractViolation


# --- Slippage ---------------------------------------------------------------
def test_no_slippage_returns_the_reference() -> None:
    model = NoSlippage()
    assert model.fill_price(side=OrderSide.BUY, reference=Decimal("100")) == Decimal("100")
    assert model.fill_price(side=OrderSide.SELL, reference=Decimal("100")) == Decimal("100")


def test_fixed_bps_moves_against_the_trade() -> None:
    model = FixedBpsSlippage(Decimal(50))  # 0.5%
    assert model.fill_price(side=OrderSide.BUY, reference=Decimal("100")) == Decimal("100.50")
    assert model.fill_price(side=OrderSide.SELL, reference=Decimal("100")) == Decimal("99.50")


def test_fixed_bps_rejects_negative() -> None:
    with pytest.raises(ContractViolation):
        FixedBpsSlippage(Decimal(-1))


def test_zero_bps_is_frictionless_but_explicit() -> None:
    model = FixedBpsSlippage(Decimal(0))
    assert model.fill_price(side=OrderSide.BUY, reference=Decimal("100")) == Decimal("100")


def test_slippage_models_carry_a_version_for_the_run_record() -> None:
    # The run record must be able to name which slippage produced a fill (doc 03
    # §13); the bps is part of a fixed-bps model's identity.
    assert NoSlippage().version == "no-slippage/1.0"
    assert FixedBpsSlippage(Decimal(5)).version == "fixed-bps/5/1.0"
    assert FixedBpsSlippage(Decimal(5)).version != FixedBpsSlippage(Decimal(10)).version


# --- Zero cost model --------------------------------------------------------
def test_zero_cost_model_charges_nothing() -> None:
    model = ZeroCostModel()
    breakdown = model.charge(
        side=OrderSide.BUY, segment=Segment.DELIVERY, price=Decimal("100"), quantity=10
    )
    assert breakdown.total == Decimal(0)
    assert model.version == "zero-cost/1.0"


# --- Statutory model: delivery ---------------------------------------------
def test_delivery_buy_applies_stt_both_sides_and_stamp_on_buy() -> None:
    model = StatutoryCostModel()
    # Turnover 1000 * 100 = 100_000.
    breakdown = model.charge(
        side=OrderSide.BUY, segment=Segment.DELIVERY, price=Decimal("100"), quantity=1000
    )
    assert breakdown.securities_transaction_tax == Decimal("100")  # 0.1% of 100_000
    assert breakdown.stamp_duty == Decimal("15")  # 0.015% of 100_000, buy-side
    assert breakdown.exchange_transaction_charge == Decimal("2.97")  # 0.00297%
    assert breakdown.sebi_charges == Decimal("0.1")  # 0.0001%
    # GST is 18% of (brokerage 0 + exchange 2.97 + sebi 0.1) = 0.5526.
    assert breakdown.gst == Decimal("0.5526")


def test_delivery_sell_has_stt_but_no_stamp_duty() -> None:
    model = StatutoryCostModel()
    breakdown = model.charge(
        side=OrderSide.SELL, segment=Segment.DELIVERY, price=Decimal("100"), quantity=1000
    )
    assert breakdown.securities_transaction_tax == Decimal("100")  # delivery STT both sides
    assert breakdown.stamp_duty == Decimal(0)  # stamp duty is buy-side only


# --- Statutory model: intraday ---------------------------------------------
def test_intraday_stt_is_sell_side_only() -> None:
    model = StatutoryCostModel()
    buy = model.charge(
        side=OrderSide.BUY, segment=Segment.INTRADAY, price=Decimal("100"), quantity=1000
    )
    sell = model.charge(
        side=OrderSide.SELL, segment=Segment.INTRADAY, price=Decimal("100"), quantity=1000
    )
    assert buy.securities_transaction_tax == Decimal(0)  # no STT on intraday buy
    assert sell.securities_transaction_tax == Decimal("25")  # 0.025% of 100_000


def test_intraday_and_delivery_costs_differ() -> None:
    model = StatutoryCostModel()
    delivery = model.charge(
        side=OrderSide.BUY, segment=Segment.DELIVERY, price=Decimal("100"), quantity=1000
    )
    intraday = model.charge(
        side=OrderSide.BUY, segment=Segment.INTRADAY, price=Decimal("100"), quantity=1000
    )
    assert delivery.total != intraday.total


# --- Statutory model: validation and versioning ----------------------------
def test_statutory_model_rejects_bad_inputs() -> None:
    model = StatutoryCostModel()
    with pytest.raises(ContractViolation):
        model.charge(side=OrderSide.BUY, segment=Segment.DELIVERY, price=Decimal("-1"), quantity=1)
    with pytest.raises(ContractViolation):
        model.charge(side=OrderSide.BUY, segment=Segment.DELIVERY, price=Decimal("1"), quantity=0)


def test_model_carries_a_version_and_can_be_retagged() -> None:
    model = StatutoryCostModel()
    assert model.version == "nse-cash-equity/2024.1"
    assert model.with_version("nse-cash-equity/2025.1").version == "nse-cash-equity/2025.1"


def test_schedule_is_configurable() -> None:
    # A schedule with everything zeroed except a custom flat brokerage proves the
    # rates are data, not code.
    schedule = StatutoryChargeSchedule(
        exchange_transaction_rate=Decimal(0),
        sebi_charge_rate=Decimal(0),
        gst_rate=Decimal(0),
        delivery=SegmentCharges(
            stt_buy_rate=Decimal(0),
            stt_sell_rate=Decimal(0),
            stamp_duty_buy_rate=Decimal(0),
            brokerage_rate=Decimal("0.0003"),
            brokerage_cap=Decimal("20"),
        ),
        intraday=SegmentCharges(
            stt_buy_rate=Decimal(0),
            stt_sell_rate=Decimal(0),
            stamp_duty_buy_rate=Decimal(0),
        ),
    )
    model = StatutoryCostModel(schedule=schedule, version="custom/1.0")
    # Turnover 100_000 * 0.0003 = 30, capped at 20.
    breakdown = model.charge(
        side=OrderSide.BUY, segment=Segment.DELIVERY, price=Decimal("100"), quantity=1000
    )
    assert breakdown.brokerage == Decimal("20")
    assert breakdown.total == Decimal("20")


def test_default_schedule_is_the_wired_default() -> None:
    assert StatutoryCostModel().schedule is DEFAULT_CHARGE_SCHEDULE


# --- CostBreakdown ----------------------------------------------------------
def test_breakdown_total_sums_every_component() -> None:
    breakdown = CostBreakdown(
        brokerage=Decimal("1"),
        exchange_transaction_charge=Decimal("2"),
        securities_transaction_tax=Decimal("3"),
        stamp_duty=Decimal("4"),
        sebi_charges=Decimal("5"),
        gst=Decimal("6"),
    )
    assert breakdown.total == Decimal("21")


def test_breakdowns_aggregate_component_wise() -> None:
    a = CostBreakdown(brokerage=Decimal("1"), gst=Decimal("2"))
    b = CostBreakdown(brokerage=Decimal("3"), securities_transaction_tax=Decimal("4"))
    combined = a + b
    assert combined.brokerage == Decimal("4")
    assert combined.gst == Decimal("2")
    assert combined.securities_transaction_tax == Decimal("4")


def test_breakdown_rejects_negative_components() -> None:
    with pytest.raises(ContractViolation):
        CostBreakdown(brokerage=Decimal("-1"))


# --- Holding-duration tax classification ------------------------------------
def test_intraday_is_never_a_capital_gain() -> None:
    assert classify_gain(Segment.INTRADAY, holding_days=None) is TaxTreatment.INTRADAY
    assert classify_gain(Segment.INTRADAY, holding_days=500) is TaxTreatment.INTRADAY


def test_delivery_ltcg_stcg_boundary() -> None:
    assert classify_gain(Segment.DELIVERY, holding_days=365) is TaxTreatment.STCG
    assert classify_gain(Segment.DELIVERY, holding_days=366) is TaxTreatment.LTCG


def test_delivery_classification_requires_a_holding_period() -> None:
    with pytest.raises(ContractViolation):
        classify_gain(Segment.DELIVERY, holding_days=None)


def test_negative_holding_period_is_rejected() -> None:
    with pytest.raises(ContractViolation):
        classify_gain(Segment.DELIVERY, holding_days=-1)
