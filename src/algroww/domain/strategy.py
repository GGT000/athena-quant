"""Strategy port and value types (doc 04): strategies emit *intent*, never orders.

A strategy is a pure hypothesis about the market: given what is knowable at a decision
instant, it expresses a *desired relative allocation* — never absolute share counts, never
capital, never orders (doc 04 §5, §6). Sizing that intent into orders is the Portfolio
Engine's job (doc 05); routing orders is the Execution Engine's. Keeping the strategy on
the far side of that line is what lets the same strategy run unchanged in backtest, paper,
and live, and what makes a strategy testable as a deterministic function.

The strategy also never touches the data or broker ports directly (doc 04 §5.4). It is
handed an :class:`Observation` — a point-in-time snapshot already bound to the decision
instant ``K`` by the engine — so it *cannot* express a query that reads the future.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from algroww.data.market_data import Bar
from algroww.domain.features import FeatureEngine, FeatureId
from algroww.foundation.core.identifiers import Symbol


@dataclass(frozen=True, slots=True)
class Observation:
    """Everything a strategy may see at a decision instant ``K`` (doc 04 §5.4).

    ``bars`` holds only bars knowable at ``as_of`` (the engine builds it via the
    data port's point-in-time query), so the observation is structurally
    incapable of carrying lookahead.
    """

    as_of: datetime
    bars: Mapping[Symbol, Bar]


@dataclass(frozen=True, slots=True)
class Intent:
    """A desired *relative* allocation across instruments (doc 04 §6).

    Weights are relative and unitless — a weight of ``1`` means "this instrument"
    without asserting how much capital that is. The Portfolio Engine turns weights
    into orders against actual capital; the strategy never sees money.
    """

    target_weights: Mapping[Symbol, Decimal]


class Strategy(Protocol):
    """A pure, deterministic mapping from observation to intent (doc 04 §5).

    Implementations must be side-effect free: the same observation always yields
    the same intent, and evaluation touches no external state.
    """

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent: ...


class BuyAndHoldStrategy:
    """The trivial reference strategy: hold one instrument at full relative weight.

    Deliberately minimal — it exists to exercise the driver end-to-end, not to be
    a research artefact. It proves the strategy seam works before any real signal
    logic is written.
    """

    def __init__(self, symbol: Symbol) -> None:
        self._symbol = symbol

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent:
        return Intent(target_weights={self._symbol: Decimal(1)})


class FeatureThresholdStrategy:
    """An equal-weight long strategy driven by a single feature (doc 04 §4, §8).

    The first reference strategy that consumes the Feature Engine: for each
    instrument in its declared universe it asks the injected :class:`FeatureEngine`
    for ``feature_id`` as-of the decision instant ``K`` and takes an equal-weight
    long position in every instrument whose value exceeds ``threshold``. It never
    computes features itself (doc 04 §5.4) and emits only relative intent — the
    weights are equal and unitless, never capital or shares (doc 04 §6).

    Instruments with insufficient feature data are simply not selected — the
    defined insufficient-data state flows through as "no position", never a
    fabricated signal (doc 04 §10).
    """

    def __init__(
        self,
        *,
        engine: FeatureEngine,
        feature_id: FeatureId,
        universe: Sequence[Symbol],
        threshold: Decimal = Decimal(0),
    ) -> None:
        self._engine = engine
        self._feature_id = feature_id
        self._universe = tuple(universe)
        self._threshold = threshold

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent:
        selected = [
            symbol
            for symbol in self._universe
            if (value := self._engine.compute(self._feature_id, symbol, as_of)).is_sufficient
            and value.require() > self._threshold
        ]
        weight = Decimal(1)
        return Intent(target_weights={symbol: weight for symbol in selected})

