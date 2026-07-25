"""Indian-market cost, tax, and slippage models (doc 03 §8).

Frictionless backtests are a primary source of false edges, so realistic frictions are a
first-class, *pluggable, versioned* concern here. This module holds three contracts and
their v1 reference implementations:

- :class:`SlippageModel` — the gap between the decision reference price (v1: the next
  session's open) and the achievable execution price. Affects the *fill price*. The v1
  default is fixed-basis-points (doc 03 §13); a volume/volatility-scaled model is a
  designed-for fast-follow behind the same contract.
- :class:`CostModel` — the statutory/transaction charges levied on a trade (brokerage,
  exchange transaction charge, STT, stamp duty, SEBI charges, GST). Charged *on top* of
  the traded value, so it reduces cash without moving the fill price. **The contract takes
  segment and side as explicit inputs** because Indian charges are segment-dependent
  (delivery vs. intraday STT and stamp duty differ). Every model carries a ``version`` so a
  result can record which cost model produced it (doc 03 §10).
- :func:`classify_gain` — the holding-duration-aware surface. Downstream tax treatment
  (LTCG vs. STCG) turns on holding period; making it first-class here is what lets Analytics
  (doc 11) compute tax-aware, holding-duration-aware total return later, without a redesign.

Design posture (doc 03 §8): costs and slippage are **never silently assumed zero** in a
realistic run — the frictionless :class:`ZeroCostModel` / :class:`NoSlippage` exist only to
*isolate* effects in tests and as an explicit, opt-in baseline. The concrete rates in
:data:`DEFAULT_CHARGE_SCHEDULE` are a **configurable snapshot** of NSE cash-equity charges,
not a hardcoded truth: fee structures change, so the schedule is data, versioned alongside
the model that reads it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, runtime_checkable

from algroww.execution.primitives import OrderSide
from algroww.execution.primitives import Segment as Segment
from algroww.foundation.core.errors import ContractViolation

_ZERO = Decimal(0)
_BPS_DIVISOR = Decimal(10_000)


class TaxTreatment(StrEnum):
    """How a realized gain is taxed, determined by segment and holding duration.

    Equity delivery gains are long-term (LTCG) beyond the 12-month holding
    threshold and short-term (STCG) at or below it; intraday gains are speculative
    business income and never carry a capital-gains classification.
    """

    LTCG = "ltcg"
    STCG = "stcg"
    INTRADAY = "intraday"


# The equity long-term capital-gains threshold. The statutory rule (Section 112A)
# is "held for *more than 12 calendar months*"; 365 days is a deliberate proxy for
# it that ignores leap years and month-boundary edge cases. It is exact enough for
# cost/return estimation here and is refined when Analytics (doc 11) reconciles
# realized gains against the actual tax rule.
_LTCG_THRESHOLD_DAYS = 365


def classify_gain(segment: Segment, holding_days: int | None) -> TaxTreatment:
    """Classify a realized gain for tax purposes (doc 03 §8, consumed by doc 11).

    Intraday trades are speculative income regardless of duration. Delivery trades
    require a holding period: strictly more than :data:`_LTCG_THRESHOLD_DAYS` is
    long-term, otherwise short-term. That 365-day boundary is a *proxy* for the
    statutory "more than 12 calendar months" (Section 112A) — close but not exact
    at leap-year and month boundaries, to be refined in Analytics (doc 11). A
    missing holding period for a delivery trade is a contract violation, not a
    silent default — the caller must know how long it held.
    """
    if segment is Segment.INTRADAY:
        return TaxTreatment.INTRADAY
    if holding_days is None:
        raise ContractViolation("delivery gain classification requires a holding period")
    if holding_days < 0:
        raise ContractViolation("holding period cannot be negative")
    return TaxTreatment.LTCG if holding_days > _LTCG_THRESHOLD_DAYS else TaxTreatment.STCG


# --- Slippage -----------------------------------------------------------------
@runtime_checkable
class SlippageModel(Protocol):
    """Maps a reference price to an achievable execution price (doc 03 §8).

    Buys should fill at or above, and sells at or below, the reference — slippage
    always works against the trade. Implementations must be deterministic so that
    robustness stress-testing (re-running at elevated slippage) is trivial. Like the
    :class:`CostModel`, the model is *versioned*: the run record captures which
    slippage produced a fill, so "was this edge robust to realistic costs?" can be
    answered against a named, reproducible assumption (doc 03 §13).
    """

    @property
    def version(self) -> str: ...

    def fill_price(self, *, side: OrderSide, reference: Decimal) -> Decimal: ...


class NoSlippage:
    """A frictionless slippage model: the fill is exactly the reference price.

    For isolating other effects in tests and as an explicit opt-in baseline only —
    a realistic run never assumes zero slippage (doc 03 §8).
    """

    @property
    def version(self) -> str:
        return "no-slippage/1.0"

    def fill_price(self, *, side: OrderSide, reference: Decimal) -> Decimal:
        return reference


class FixedBpsSlippage:
    """The v1 default: a fixed number of basis points against the trade (doc 03 §13).

    ~5 bps is the baseline for liquid large-caps. Buys fill above and sells below
    the reference by the configured amount — simple, deterministic, and cheap to
    stress-test at 2-4x the baseline (the standing honesty practice, doc 03 §13).
    """

    def __init__(self, bps: Decimal) -> None:
        if bps < 0:
            raise ContractViolation("slippage bps must be non-negative")
        self._bps = bps

    @property
    def bps(self) -> Decimal:
        return self._bps

    @property
    def version(self) -> str:
        # The bps is part of the identity: two fixed-bps models at different rates
        # are different assumptions, and the record must tell them apart.
        return f"fixed-bps/{self._bps}/1.0"

    def fill_price(self, *, side: OrderSide, reference: Decimal) -> Decimal:
        adjustment = reference * self._bps / _BPS_DIVISOR
        return reference + adjustment if side is OrderSide.BUY else reference - adjustment


# --- Statutory transaction costs ---------------------------------------------
@dataclass(frozen=True, slots=True)
class CostBreakdown:
    """The itemised statutory cost of a single fill (doc 03 §8).

    Kept as components rather than one number so a result can be audited and so
    tax-aware analysis can treat each charge correctly. All values are
    non-negative rupee amounts.
    """

    brokerage: Decimal = _ZERO
    exchange_transaction_charge: Decimal = _ZERO
    securities_transaction_tax: Decimal = _ZERO
    stamp_duty: Decimal = _ZERO
    sebi_charges: Decimal = _ZERO
    gst: Decimal = _ZERO

    def __post_init__(self) -> None:
        for name in (
            "brokerage",
            "exchange_transaction_charge",
            "securities_transaction_tax",
            "stamp_duty",
            "sebi_charges",
            "gst",
        ):
            if getattr(self, name) < 0:
                raise ContractViolation(f"{name} cannot be negative")

    @classmethod
    def zero(cls) -> CostBreakdown:
        """A frictionless breakdown — every component is zero."""
        return cls()

    @property
    def total(self) -> Decimal:
        """The all-in cost of the fill: the sum of every statutory component."""
        return (
            self.brokerage
            + self.exchange_transaction_charge
            + self.securities_transaction_tax
            + self.stamp_duty
            + self.sebi_charges
            + self.gst
        )

    def __add__(self, other: object) -> CostBreakdown:
        """Aggregate two breakdowns component-wise (e.g. across a run's fills)."""
        if not isinstance(other, CostBreakdown):
            return NotImplemented
        return CostBreakdown(
            brokerage=self.brokerage + other.brokerage,
            exchange_transaction_charge=(
                self.exchange_transaction_charge + other.exchange_transaction_charge
            ),
            securities_transaction_tax=(
                self.securities_transaction_tax + other.securities_transaction_tax
            ),
            stamp_duty=self.stamp_duty + other.stamp_duty,
            sebi_charges=self.sebi_charges + other.sebi_charges,
            gst=self.gst + other.gst,
        )


@dataclass(frozen=True, slots=True)
class SegmentCharges:
    """The segment-dependent charge rates (fractions of turnover).

    In the Indian cash market STT and stamp duty differ by segment and by side:
    delivery STT applies to both sides, intraday STT only to the sell; stamp duty
    is a buy-side charge in both segments. Brokerage is modeled as a rate with an
    optional per-fill cap (discount brokers cap intraday brokerage).
    """

    stt_buy_rate: Decimal
    stt_sell_rate: Decimal
    stamp_duty_buy_rate: Decimal
    brokerage_rate: Decimal = _ZERO
    brokerage_cap: Decimal | None = None

    def __post_init__(self) -> None:
        for name in ("stt_buy_rate", "stt_sell_rate", "stamp_duty_buy_rate", "brokerage_rate"):
            if getattr(self, name) < 0:
                raise ContractViolation(f"{name} cannot be negative")
        if self.brokerage_cap is not None and self.brokerage_cap < 0:
            raise ContractViolation("brokerage_cap cannot be negative")


@dataclass(frozen=True, slots=True)
class StatutoryChargeSchedule:
    """A versioned, configurable snapshot of NSE cash-equity charge rates (doc 03 §8).

    Exchange transaction charge, SEBI charges, and GST are segment-independent;
    STT, stamp duty, and brokerage are carried per segment. Rates are data, not
    code: as fee structures change, a new schedule (and model version) is minted
    rather than editing logic.
    """

    exchange_transaction_rate: Decimal
    sebi_charge_rate: Decimal
    gst_rate: Decimal
    delivery: SegmentCharges
    intraday: SegmentCharges

    def __post_init__(self) -> None:
        for name in ("exchange_transaction_rate", "sebi_charge_rate", "gst_rate"):
            if getattr(self, name) < 0:
                raise ContractViolation(f"{name} cannot be negative")

    def for_segment(self, segment: Segment) -> SegmentCharges:
        if segment is Segment.DELIVERY:
            return self.delivery
        return self.intraday


# A configurable snapshot of NSE cash-equity charges — NOT a hardcoded truth.
# Rates: STT delivery 0.10% both sides / intraday 0.025% sell-only; stamp duty
# 0.015% (delivery) and 0.003% (intraday) buy-side; exchange transaction charge
# ~0.00297%; SEBI charges 0.0001% (Rs 10/crore); GST 18% on brokerage + exchange
# + SEBI. Brokerage defaults to zero (delivery discount-broker convention).
DEFAULT_CHARGE_SCHEDULE = StatutoryChargeSchedule(
    exchange_transaction_rate=Decimal("0.0000297"),
    sebi_charge_rate=Decimal("0.000001"),
    gst_rate=Decimal("0.18"),
    delivery=SegmentCharges(
        stt_buy_rate=Decimal("0.001"),
        stt_sell_rate=Decimal("0.001"),
        stamp_duty_buy_rate=Decimal("0.00015"),
    ),
    intraday=SegmentCharges(
        stt_buy_rate=_ZERO,
        stt_sell_rate=Decimal("0.00025"),
        stamp_duty_buy_rate=Decimal("0.00003"),
    ),
)


@runtime_checkable
class CostModel(Protocol):
    """Computes the statutory cost of a fill (doc 03 §8).

    ``version`` identifies the model so a result records which costs produced it
    (doc 03 §10). ``charge`` takes segment and side as explicit inputs because the
    charges depend on both. Turnover is ``price * quantity`` at the executed price.
    """

    @property
    def version(self) -> str: ...

    def charge(
        self, *, side: OrderSide, segment: Segment, price: Decimal, quantity: int
    ) -> CostBreakdown: ...


class ZeroCostModel:
    """A frictionless cost model — every fill is free.

    For isolating slippage/return effects in tests and as an explicit opt-in
    baseline. A realistic run wires a :class:`StatutoryCostModel` instead.
    """

    _VERSION = "zero-cost/1.0"

    @property
    def version(self) -> str:
        return self._VERSION

    def charge(
        self, *, side: OrderSide, segment: Segment, price: Decimal, quantity: int
    ) -> CostBreakdown:
        return CostBreakdown.zero()


class StatutoryCostModel:
    """The v1 Indian cash-equity cost model (doc 03 §8).

    Applies a versioned :class:`StatutoryChargeSchedule`: STT and stamp duty by
    segment and side, exchange transaction charge and SEBI charges on both sides,
    GST on the sum of brokerage, exchange, and SEBI charges. Deterministic and
    exact (``Decimal`` throughout) so results reproduce byte-for-byte.
    """

    def __init__(
        self,
        *,
        schedule: StatutoryChargeSchedule = DEFAULT_CHARGE_SCHEDULE,
        version: str = "nse-cash-equity/2024.1",
    ) -> None:
        self._schedule = schedule
        self._version = version

    @property
    def version(self) -> str:
        return self._version

    @property
    def schedule(self) -> StatutoryChargeSchedule:
        return self._schedule

    def charge(
        self, *, side: OrderSide, segment: Segment, price: Decimal, quantity: int
    ) -> CostBreakdown:
        if price < 0:
            raise ContractViolation("fill price cannot be negative")
        if quantity <= 0:
            raise ContractViolation("fill quantity must be positive")
        turnover = price * quantity
        sc = self._schedule.for_segment(segment)

        brokerage = sc.brokerage_rate * turnover
        if sc.brokerage_cap is not None and brokerage > sc.brokerage_cap:
            brokerage = sc.brokerage_cap
        exchange = self._schedule.exchange_transaction_rate * turnover
        sebi = self._schedule.sebi_charge_rate * turnover
        stt_rate = sc.stt_buy_rate if side is OrderSide.BUY else sc.stt_sell_rate
        stt = stt_rate * turnover
        # Stamp duty is a buy-side charge only.
        stamp = sc.stamp_duty_buy_rate * turnover if side is OrderSide.BUY else _ZERO
        gst = self._schedule.gst_rate * (brokerage + exchange + sebi)

        return CostBreakdown(
            brokerage=brokerage,
            exchange_transaction_charge=exchange,
            securities_transaction_tax=stt,
            stamp_duty=stamp,
            sebi_charges=sebi,
            gst=gst,
        )

    def with_version(self, version: str) -> StatutoryCostModel:
        """Return a copy tagged with a new version (e.g. when the schedule changes)."""
        return StatutoryCostModel(schedule=self._schedule, version=version)

    def with_schedule(
        self, schedule: StatutoryChargeSchedule, *, version: str
    ) -> StatutoryCostModel:
        """Return a copy carrying a new schedule and the version that describes it."""
        return StatutoryCostModel(schedule=replace(schedule), version=version)
