"""athena.execution — broker-agnostic execution boundary (doc 06).

See README.md and docs/06_EXECUTION_AND_BROKER_ARCHITECTURE.md.
"""

from __future__ import annotations

from athena.execution.broker import (
    Broker,
    Fill,
    Order,
    OrderSide,
    SimulatedBroker,
)

__all__ = [
    "Broker",
    "Fill",
    "Order",
    "OrderSide",
    "SimulatedBroker",
]

