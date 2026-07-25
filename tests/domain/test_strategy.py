"""Strategy tests (doc 04 §5, §6, §8): strategies emit relative intent, never orders.

The feature-backed reference strategy proves the Feature -> Strategy seam: a strategy
consumes the Feature Engine as-of ``K`` and expresses intent as equal, unitless weights.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.domain.features import FeatureEngine, FeatureRegistry, Momentum
from algroww.domain.strategy import (
    BuyAndHoldStrategy,
    FeatureThresholdStrategy,
    Observation,
)
from algroww.foundation.core.identifiers import Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")


def _bar(symbol: Symbol, day: int, close: str) -> Bar:
    return Bar(
        symbol=symbol,
        session=date(2024, 1, day),
        open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
        close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
        open=Decimal(close),
        high=Decimal("9999"),
        low=Decimal("1"),
        close=Decimal(close),
        volume=1000,
    )


def _close_at(day: int) -> datetime:
    return datetime(2024, 1, day, 15, 30, tzinfo=UTC)


def _engine(*bars: Bar, momentum: Momentum) -> FeatureEngine:
    registry = FeatureRegistry()
    registry.register(momentum)
    return FeatureEngine(registry, InMemoryMarketData(bars))


def test_buy_and_hold_targets_one_symbol_fully() -> None:
    strategy = BuyAndHoldStrategy(_A)
    intent = strategy.evaluate(_close_at(1), Observation(as_of=_close_at(1), bars={}))
    assert intent.target_weights == {_A: Decimal(1)}


def test_feature_strategy_selects_only_instruments_above_threshold() -> None:
    momentum = Momentum(window=1)
    engine = _engine(
        _bar(_A, 1, "100"),
        _bar(_A, 2, "110"),  # A momentum +10% (> 0)
        _bar(_B, 1, "100"),
        _bar(_B, 2, "90"),  # B momentum -10% (<= 0)
        momentum=momentum,
    )
    strategy = FeatureThresholdStrategy(
        engine=engine,
        feature_id=momentum.feature_id,
        universe=(_A, _B),
        threshold=Decimal(0),
    )
    intent = strategy.evaluate(_close_at(2), Observation(as_of=_close_at(2), bars={}))
    assert intent.target_weights == {_A: Decimal(1)}


def test_feature_strategy_skips_insufficient_instruments() -> None:
    momentum = Momentum(window=1)
    engine = _engine(
        _bar(_A, 1, "100"),
        _bar(_A, 2, "110"),  # A has enough history
        _bar(_B, 1, "100"),  # B lacks a second close -> insufficient, never fabricated
        momentum=momentum,
    )
    strategy = FeatureThresholdStrategy(
        engine=engine,
        feature_id=momentum.feature_id,
        universe=(_A, _B),
    )
    intent = strategy.evaluate(_close_at(2), Observation(as_of=_close_at(2), bars={}))
    assert intent.target_weights == {_A: Decimal(1)}


def test_feature_strategy_is_flat_when_nothing_qualifies() -> None:
    momentum = Momentum(window=1)
    engine = _engine(
        _bar(_A, 1, "100"),
        _bar(_A, 2, "90"),  # negative momentum
        momentum=momentum,
    )
    strategy = FeatureThresholdStrategy(
        engine=engine,
        feature_id=momentum.feature_id,
        universe=(_A,),
    )
    intent = strategy.evaluate(_close_at(2), Observation(as_of=_close_at(2), bars={}))
    assert intent.target_weights == {}
