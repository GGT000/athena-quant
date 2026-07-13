"""athena.execution — broker-agnostic execution boundary (doc 06).

See README.md and docs/06_EXECUTION_AND_BROKER_ARCHITECTURE.md.
"""

from __future__ import annotations

from athena.execution.broker import (
    Broker,
    Fill,
    Order,
    SimulatedBroker,
)
from athena.execution.costs import (
    DEFAULT_CHARGE_SCHEDULE,
    CostBreakdown,
    CostModel,
    FixedBpsSlippage,
    NoSlippage,
    SegmentCharges,
    SlippageModel,
    StatutoryChargeSchedule,
    StatutoryCostModel,
    TaxTreatment,
    ZeroCostModel,
    classify_gain,
)
from athena.execution.primitives import OrderSide, Segment

__all__ = [
    "DEFAULT_CHARGE_SCHEDULE",
    "Broker",
    "CostBreakdown",
    "CostModel",
    "Fill",
    "FixedBpsSlippage",
    "NoSlippage",
    "Order",
    "OrderSide",
    "Segment",
    "SegmentCharges",
    "SimulatedBroker",
    "SlippageModel",
    "StatutoryChargeSchedule",
    "StatutoryCostModel",
    "TaxTreatment",
    "ZeroCostModel",
    "classify_gain",
]

