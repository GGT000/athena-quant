"""Feature Engine tests (doc 04 §4, §10, §11).

The two things that make this layer trustworthy: point-in-time correctness (no
lookahead through a feature, insufficient data is explicit) and identity/determinism
(one id = one computation, deterministic dependency-graph resolution, no undeclared
reads). Reference features are exercised on hand-computable fixtures.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, getcontext, localcontext

import pytest

from algroww.data.market_data import Bar, InMemoryMarketData
from algroww.domain.features import (
    CrossSectionalRank,
    FeatureContext,
    FeatureEngine,
    FeatureId,
    FeatureRegistry,
    FeatureValue,
    Momentum,
    PriceToMovingAverageRatio,
    RollingVolatility,
    SimpleMovingAverage,
)
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.core.numeric import DECIMAL_PRECISION, install_decimal_context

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


def _engine(*bars: Bar, features: tuple[object, ...] = ()) -> FeatureEngine:
    registry = FeatureRegistry()
    for feature in features:
        registry.register(feature)  # type: ignore[arg-type]
    return FeatureEngine(registry, InMemoryMarketData(bars))


# --- FeatureValue -----------------------------------------------------------
def test_feature_value_sufficient_and_insufficient() -> None:
    assert FeatureValue.of(Decimal("1")).is_sufficient
    assert FeatureValue.of(Decimal("1")).require() == Decimal("1")
    assert not FeatureValue.insufficient().is_sufficient


def test_requiring_insufficient_value_fails_loudly() -> None:
    with pytest.raises(ContractViolation):
        FeatureValue.insufficient().require()


# --- FeatureId & registry identity ------------------------------------------
def test_feature_id_rejects_blank_parts() -> None:
    with pytest.raises(ContractViolation):
        FeatureId(name="", version="1.0")
    with pytest.raises(ContractViolation):
        FeatureId(name="x", version=" ")


def test_registry_is_idempotent_for_the_same_object() -> None:
    registry = FeatureRegistry()
    sma = SimpleMovingAverage(window=5)
    registry.register(sma)
    registry.register(sma)  # same object -> no-op
    assert sma.feature_id in registry


def test_registry_refuses_two_definitions_under_one_identity() -> None:
    registry = FeatureRegistry()
    registry.register(SimpleMovingAverage(window=5))
    # A distinct object claiming the same id is refused — one identity, one computation.
    with pytest.raises(ContractViolation):
        registry.register(SimpleMovingAverage(window=5))


def test_registry_get_unknown_is_fatal() -> None:
    registry = FeatureRegistry()
    with pytest.raises(ContractViolation):
        registry.get(FeatureId(name="missing", version="1.0"))


# --- Simple moving average --------------------------------------------------
def test_sma_is_insufficient_until_the_window_is_filled() -> None:
    sma = SimpleMovingAverage(window=3)
    engine = _engine(
        _bar(_A, 1, "100"), _bar(_A, 2, "200"), _bar(_A, 3, "300"), features=(sma,)
    )
    # Only two bars knowable at close of day 2 -> insufficient for a 3-window.
    assert not engine.compute(sma.feature_id, _A, _close_at(2)).is_sufficient
    # Three bars knowable at close of day 3 -> (100+200+300)/3 = 200.
    assert engine.compute(sma.feature_id, _A, _close_at(3)).require() == Decimal("200")


def test_sma_rejects_non_positive_window() -> None:
    with pytest.raises(ContractViolation):
        SimpleMovingAverage(window=0)


# --- Momentum ---------------------------------------------------------------
def test_momentum_is_the_return_over_the_window() -> None:
    mom = Momentum(window=2)
    engine = _engine(
        _bar(_A, 1, "100"), _bar(_A, 2, "110"), _bar(_A, 3, "121"), features=(mom,)
    )
    # Needs window+1 = 3 closes. At close of day 3: 121/100 - 1 = 0.21.
    assert not engine.compute(mom.feature_id, _A, _close_at(2)).is_sufficient
    assert engine.compute(mom.feature_id, _A, _close_at(3)).require() == Decimal("0.21")


# --- Volatility -------------------------------------------------------------
def test_volatility_needs_enough_returns() -> None:
    vol = RollingVolatility(window=2)
    engine = _engine(
        _bar(_A, 1, "100"), _bar(_A, 2, "110"), _bar(_A, 3, "121"), features=(vol,)
    )
    # window+1 = 3 closes -> two returns (0.10, 0.10); stdev of equal returns is 0.
    assert engine.compute(vol.feature_id, _A, _close_at(3)).require() == Decimal("0")


def test_volatility_rejects_tiny_window() -> None:
    with pytest.raises(ContractViolation):
        RollingVolatility(window=1)


def test_volatility_is_deterministic_under_the_pinned_context() -> None:
    # Returns 0.10 then 0.20 -> variance 0.005, whose sqrt is irrational: the
    # ambient decimal precision decides its digits. Under the pinned context the
    # result is fixed; a rogue lower precision would round it differently, which is
    # exactly the reproducibility hole the pin closes (doc 03 §5).
    vol = RollingVolatility(window=2)
    engine = _engine(
        _bar(_A, 1, "100"), _bar(_A, 2, "110"), _bar(_A, 3, "132"), features=(vol,)
    )
    install_decimal_context()
    pinned = engine.compute(vol.feature_id, _A, _close_at(3)).require()
    assert pinned == Decimal("0.005").sqrt()  # the 28-digit canonical value
    with localcontext() as ctx:
        ctx.prec = 6  # a dependency quietly narrows precision
        low_precision = engine.compute(vol.feature_id, _A, _close_at(3)).require()
    assert low_precision != pinned  # the pin is load-bearing, not cosmetic
    assert getcontext().prec == DECIMAL_PRECISION  # scoped change did not leak


# --- No-lookahead property --------------------------------------------------
def test_a_feature_as_of_k_ignores_bars_after_k() -> None:
    sma = SimpleMovingAverage(window=2)
    # A far-future bar exists in the data but must be invisible at K.
    engine = _engine(
        _bar(_A, 1, "100"),
        _bar(_A, 2, "200"),
        _bar(_A, 10, "999999"),
        features=(sma,),
    )
    # As of close of day 2, only days 1-2 are knowable: (100+200)/2 = 150.
    assert engine.compute(sma.feature_id, _A, _close_at(2)).require() == Decimal("150")


def test_context_forbids_reading_past_k() -> None:
    engine = _engine(_bar(_A, 1, "100"))
    ctx = FeatureContext(
        engine=engine,
        declared=frozenset(),
        as_of=_close_at(1),
        stack=(),
    )
    with pytest.raises(ContractViolation):
        ctx.history(_A, _close_at(5))  # reaching past K


# --- Composite dependency graph ---------------------------------------------
def test_composite_resolves_its_declared_dependency() -> None:
    sma = SimpleMovingAverage(window=2)
    ratio = PriceToMovingAverageRatio(sma=sma)
    engine = _engine(
        _bar(_A, 1, "100"), _bar(_A, 2, "300"), features=(sma, ratio)
    )
    # SMA(2) at close day 2 = 200; latest close = 300; ratio = 1.5.
    assert engine.compute(ratio.feature_id, _A, _close_at(2)).require() == Decimal("1.5")


def test_composite_propagates_insufficiency() -> None:
    sma = SimpleMovingAverage(window=5)
    ratio = PriceToMovingAverageRatio(sma=sma)
    engine = _engine(_bar(_A, 1, "100"), _bar(_A, 2, "300"), features=(sma, ratio))
    assert not engine.compute(ratio.feature_id, _A, _close_at(2)).is_sufficient


def test_undeclared_dependency_read_is_fatal() -> None:
    engine = _engine(_bar(_A, 1, "100"))
    sma_id = SimpleMovingAverage(window=2).feature_id
    ctx = FeatureContext(engine=engine, declared=frozenset(), as_of=_close_at(1), stack=())
    with pytest.raises(ContractViolation):
        ctx.dependency(sma_id, _A, _close_at(1))  # not declared


def test_cyclic_dependency_is_detected() -> None:
    # A feature that declares itself as a dependency and reads it -> cycle.
    self_id = FeatureId(name="selfref", version="1.0")

    class SelfReferential:
        @property
        def feature_id(self) -> FeatureId:
            return self_id

        @property
        def dependencies(self) -> tuple[FeatureId, ...]:
            return (self_id,)

        def compute(
            self, symbol: Symbol, as_of: datetime, ctx: FeatureContext
        ) -> FeatureValue:
            return ctx.dependency(self_id, symbol, as_of)

    engine = _engine(_bar(_A, 1, "100"), features=(SelfReferential(),))
    with pytest.raises(ContractViolation):
        engine.compute(self_id, _A, _close_at(1))


# --- Cross-sectional rank ---------------------------------------------------
def test_cross_sectional_rank_orders_the_universe() -> None:
    mom = Momentum(window=1)
    rank = CrossSectionalRank(base=mom.feature_id, universe=(_A, _B))
    engine = _engine(
        _bar(_A, 1, "100"),
        _bar(_A, 2, "110"),  # A return +10%
        _bar(_B, 1, "100"),
        _bar(_B, 2, "105"),  # B return +5%
        features=(mom, rank),
    )
    # A has the higher momentum -> rank 1.0; B the lower -> rank 0.0.
    assert engine.compute(rank.feature_id, _A, _close_at(2)).require() == Decimal("1")
    assert engine.compute(rank.feature_id, _B, _close_at(2)).require() == Decimal("0")


def test_cross_sectional_rank_insufficient_when_alone() -> None:
    mom = Momentum(window=1)
    rank = CrossSectionalRank(base=mom.feature_id, universe=(_A, _B))
    engine = _engine(
        _bar(_A, 1, "100"),
        _bar(_A, 2, "110"),  # only A has enough history
        _bar(_B, 1, "100"),
        features=(mom, rank),
    )
    assert not engine.compute(rank.feature_id, _A, _close_at(2)).is_sufficient


def test_cross_sectional_rank_requires_a_universe() -> None:
    with pytest.raises(ContractViolation):
        CrossSectionalRank(base=FeatureId(name="x", version="1.0"), universe=())


# --- Determinism ------------------------------------------------------------
def test_same_inputs_yield_the_same_value() -> None:
    sma = SimpleMovingAverage(window=2)
    engine = _engine(_bar(_A, 1, "100"), _bar(_A, 2, "200"), features=(sma,))
    first = engine.compute(sma.feature_id, _A, _close_at(2))
    second = engine.compute(sma.feature_id, _A, _close_at(2))
    assert first == second
