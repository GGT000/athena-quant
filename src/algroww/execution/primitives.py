"""Leaf market primitives shared across the execution ring (docs 03/06).

These tiny value types — the side of a trade and the segment it settles in — are
depended on by both the cost models (:mod:`algroww.execution.costs`) and the order
types (:mod:`algroww.execution.broker`). Housing them in a leaf module keeps the
dependency acyclic: primitives -> costs -> broker.
"""

from __future__ import annotations

from enum import StrEnum


class OrderSide(StrEnum):
    """Direction of an order or fill."""

    BUY = "buy"
    SELL = "sell"


class Segment(StrEnum):
    """The trading segment a fill belongs to (doc 03 §8).

    Delivery (compulsory settlement, position held across sessions) and intraday
    (squared off same session) attract different statutory charges. Futures and
    options segments are designed-for and slot in as new members without reshaping
    any contract.
    """

    DELIVERY = "delivery"
    INTRADAY = "intraday"
