"""The Feature Engine (doc 04 §4): point-in-time inputs to decisions, never decisions.

Features are the derived quantities strategies reason about — moving averages, momentum,
volatility, cross-sectional ranks, and composites of these. The engine computes them from
the Data Engine's point-in-time series, under one non-negotiable guarantee: **a feature
computed as-of ``K`` uses only information knowable by ``K``** (doc 04 §4.2). Because inputs
arrive exclusively through the injected :class:`~algroww.data.market_data.MarketDataPort`
(which enforces point-in-time access) and a feature may only touch its *declared* inputs,
lookahead cannot enter through a feature.

Three mechanisms carry the layer's honesty (doc 04 §4.3, §10):

- **Identity and versioning.** A feature has a canonical :class:`FeatureId` (name +
  version). The :class:`FeatureRegistry` refuses to let two different definitions share one
  identity, so a named feature means exactly one computation — the basis of comparability
  and reproducibility.
- **Declared dependencies, deterministically resolved.** A composite feature declares the
  features it depends on; the engine resolves that graph on demand, detects cycles, and
  forbids reading an *undeclared* dependency — the mechanism that catches hidden lookahead
  paths.
- **Insufficient data is an explicit state, never fabricated.** When a feature's inputs are
  too short (a newly listed name, thin history), it yields :meth:`FeatureValue.insufficient`
  rather than a forward-filled or invented number (doc 04 §10). Silently fabricating a value
  is the exact dishonesty this layer exists to prevent.

The engine owns computation only. It does not fetch from providers (it consumes the Data
Engine), make trading decisions (the Strategy Engine does), or persist results (the
data/experiment layers do).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from algroww.data.market_data import Bar, MarketDataPort
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol


@dataclass(frozen=True, slots=True)
class FeatureId:
    """The canonical identity of a feature: a name and a definition version.

    Two features with the same name but different computations must carry
    different versions; the registry enforces that one identity maps to exactly
    one definition (doc 04 §4.3, §4.5).
    """

    name: str
    version: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ContractViolation("feature name cannot be blank")
        if not self.version.strip():
            raise ContractViolation("feature version cannot be blank")

    def __str__(self) -> str:
        return f"{self.name}@{self.version}"


@dataclass(frozen=True, slots=True)
class FeatureValue:
    """A feature's output as-of ``K``, or the explicit insufficient-data state.

    A ``None`` magnitude means "insufficient data" — a first-class, defined
    outcome (doc 04 §10), not a fabricated value. Consumers must check
    :attr:`is_sufficient` (or use :meth:`require`) before relying on the number.
    """

    magnitude: Decimal | None = None

    @classmethod
    def of(cls, magnitude: Decimal) -> FeatureValue:
        """A sufficient value carrying a concrete magnitude."""
        return cls(magnitude=magnitude)

    @classmethod
    def insufficient(cls) -> FeatureValue:
        """The defined insufficient-data state (e.g. too little history)."""
        return cls(magnitude=None)

    @property
    def is_sufficient(self) -> bool:
        return self.magnitude is not None

    def require(self) -> Decimal:
        """Return the magnitude, or fail loudly if the value is insufficient."""
        if self.magnitude is None:
            raise ContractViolation("required a sufficient feature value but got insufficient data")
        return self.magnitude


@runtime_checkable
class Feature(Protocol):
    """A pluggable, point-in-time computation (doc 04 §4.2).

    ``feature_id`` is its canonical identity; ``dependencies`` are the other
    features it is allowed to read (empty for a base feature that reads only data).
    ``compute`` returns the value for one instrument as-of ``K``, using only the
    :class:`FeatureContext` — never global state, never a direct provider call.
    """

    @property
    def feature_id(self) -> FeatureId: ...

    @property
    def dependencies(self) -> Sequence[FeatureId]: ...

    def compute(self, symbol: Symbol, as_of: datetime, ctx: FeatureContext) -> FeatureValue: ...


class FeatureContext:
    """The bounded view a feature is given while computing (doc 04 §4.2, §10).

    It exposes exactly two things: point-in-time price history (from the Data
    Engine) and the values of *declared* dependency features. Reading an undeclared
    dependency, or asking about a time after the current ``K``, is a contract
    violation — this is how undeclared-lookahead paths are caught. The context is
    created per computation by the engine; features never construct their own.
    """

    def __init__(
        self,
        *,
        engine: FeatureEngine,
        declared: frozenset[FeatureId],
        as_of: datetime,
        stack: tuple[tuple[FeatureId, Symbol], ...],
    ) -> None:
        self._engine = engine
        self._declared = declared
        self._as_of = as_of
        self._stack = stack

    def history(self, symbol: Symbol, as_of: datetime) -> Sequence[Bar]:
        """Point-in-time bar history for ``symbol`` knowable at ``as_of``.

        ``as_of`` may not exceed the ``K`` this computation is bound to — a feature
        cannot reach forward in time even for its own inputs.
        """
        self._guard_as_of(as_of)
        return self._engine.market_data.history_as_of(symbol, as_of)

    def dependency(self, feature_id: FeatureId, symbol: Symbol, as_of: datetime) -> FeatureValue:
        """The value of a *declared* dependency feature for ``symbol`` as-of ``as_of``.

        Cross-sectional features use this to read a base feature across the
        universe; composites use it to read their inputs for the same instrument.
        Reading an undeclared feature is fatal (doc 04 §10).
        """
        if feature_id not in self._declared:
            raise ContractViolation(
                f"feature read undeclared dependency {feature_id}; declare it to use it"
            )
        self._guard_as_of(as_of)
        return self._engine.resolve(feature_id, symbol, as_of, self._stack)

    def _guard_as_of(self, as_of: datetime) -> None:
        if as_of > self._as_of:
            raise ContractViolation("a feature may not read data after its knowledge time K")


class FeatureRegistry:
    """A discoverable catalog mapping each :class:`FeatureId` to one definition.

    The core guarantee (doc 04 §4.3): one identity, one computation. Registering a
    second, different feature under an existing id is refused, defeating the "two
    subtly different definitions of the same thing" problem. Re-registering the
    exact same object is idempotent.
    """

    def __init__(self) -> None:
        self._features: dict[FeatureId, Feature] = {}

    def register(self, feature: Feature) -> None:
        existing = self._features.get(feature.feature_id)
        if existing is not None and existing is not feature:
            raise ContractViolation(
                f"feature id {feature.feature_id} is already registered to a different definition"
            )
        self._features[feature.feature_id] = feature

    def get(self, feature_id: FeatureId) -> Feature:
        feature = self._features.get(feature_id)
        if feature is None:
            raise ContractViolation(f"no feature registered under {feature_id}")
        return feature

    def __contains__(self, feature_id: FeatureId) -> bool:
        return feature_id in self._features

    def ids(self) -> Sequence[FeatureId]:
        """All registered ids, in registration order, for discovery."""
        return tuple(self._features)


class FeatureEngine:
    """Resolves and evaluates features under point-in-time discipline (doc 04 §4).

    Holds the registry and the injected data port. ``compute`` evaluates a feature
    for one instrument as-of ``K``, resolving any declared dependency graph on
    demand with deterministic ordering and cycle detection. The engine adds no
    lookahead of its own: every data read flows through the point-in-time port, and
    every dependency is bounded by the same ``K``.
    """

    def __init__(self, registry: FeatureRegistry, market_data: MarketDataPort) -> None:
        self._registry = registry
        self._market_data = market_data

    @property
    def market_data(self) -> MarketDataPort:
        return self._market_data

    @property
    def registry(self) -> FeatureRegistry:
        return self._registry

    def compute(self, feature_id: FeatureId, symbol: Symbol, as_of: datetime) -> FeatureValue:
        """Compute ``feature_id`` for ``symbol`` as-of ``as_of`` (the decision instant ``K``)."""
        return self.resolve(feature_id, symbol, as_of, ())

    def resolve(
        self,
        feature_id: FeatureId,
        symbol: Symbol,
        as_of: datetime,
        stack: tuple[tuple[FeatureId, Symbol], ...],
    ) -> FeatureValue:
        """The dependency-resolution recursion, carrying the in-progress ``stack``.

        This is the module-internal entry shared by :meth:`compute` (which starts
        with an empty stack) and :class:`FeatureContext` (which threads the current
        stack when resolving a declared dependency). It is deliberately public so a
        co-located :class:`FeatureContext` — one design unit with this engine — need
        not reach into a private method (doc 01 §7 rule 9). External callers use
        :meth:`compute`; ``stack`` is an internal cycle-detection detail.
        """
        key = (feature_id, symbol)
        if key in stack:
            chain = " -> ".join(f"{fid}:{sym}" for fid, sym in (*stack, key))
            raise ContractViolation(f"cyclic feature dependency: {chain}")
        feature = self._registry.get(feature_id)
        ctx = FeatureContext(
            engine=self,
            declared=frozenset(feature.dependencies),
            as_of=as_of,
            stack=(*stack, key),
        )
        return feature.compute(symbol, as_of, ctx)


# --- Reference features ------------------------------------------------------
def _closes(history: Sequence[Bar]) -> list[Decimal]:
    return [bar.close for bar in history]


@dataclass(frozen=True, slots=True)
class SimpleMovingAverage:
    """The mean of the last ``window`` closes as-of ``K`` (per-instrument, base).

    Insufficient until ``window`` bars are knowable — never averages a shorter,
    partially-fabricated series.
    """

    window: int
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.window <= 0:
            raise ContractViolation("moving-average window must be positive")

    @property
    def feature_id(self) -> FeatureId:
        return FeatureId(name=f"sma.close.{self.window}", version=self.version)

    @property
    def dependencies(self) -> Sequence[FeatureId]:
        return ()

    def compute(self, symbol: Symbol, as_of: datetime, ctx: FeatureContext) -> FeatureValue:
        closes = _closes(ctx.history(symbol, as_of))
        if len(closes) < self.window:
            return FeatureValue.insufficient()
        window = closes[-self.window :]
        return FeatureValue.of(sum(window, start=Decimal(0)) / self.window)


@dataclass(frozen=True, slots=True)
class Momentum:
    """Simple return over the last ``window`` sessions: ``close_K / close_{K-w} - 1``.

    Requires ``window + 1`` knowable closes; insufficient otherwise.
    """

    window: int
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.window <= 0:
            raise ContractViolation("momentum window must be positive")

    @property
    def feature_id(self) -> FeatureId:
        return FeatureId(name=f"momentum.{self.window}", version=self.version)

    @property
    def dependencies(self) -> Sequence[FeatureId]:
        return ()

    def compute(self, symbol: Symbol, as_of: datetime, ctx: FeatureContext) -> FeatureValue:
        closes = _closes(ctx.history(symbol, as_of))
        if len(closes) < self.window + 1:
            return FeatureValue.insufficient()
        past = closes[-self.window - 1]
        latest = closes[-1]
        return FeatureValue.of(latest / past - Decimal(1))


@dataclass(frozen=True, slots=True)
class RollingVolatility:
    """Sample standard deviation of the last ``window`` simple returns as-of ``K``.

    Requires ``window + 1`` closes (to form ``window`` returns) and ``window >= 2``
    for a sample stdev; insufficient otherwise.
    """

    window: int
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.window < 2:
            raise ContractViolation("volatility window must be at least 2")

    @property
    def feature_id(self) -> FeatureId:
        return FeatureId(name=f"volatility.{self.window}", version=self.version)

    @property
    def dependencies(self) -> Sequence[FeatureId]:
        return ()

    def compute(self, symbol: Symbol, as_of: datetime, ctx: FeatureContext) -> FeatureValue:
        closes = _closes(ctx.history(symbol, as_of))
        if len(closes) < self.window + 1:
            return FeatureValue.insufficient()
        window_closes = closes[-self.window - 1 :]
        returns = [
            window_closes[i] / window_closes[i - 1] - Decimal(1)
            for i in range(1, len(window_closes))
        ]
        mean = sum(returns, start=Decimal(0)) / len(returns)
        variance = sum(((r - mean) ** 2 for r in returns), start=Decimal(0)) / (len(returns) - 1)
        return FeatureValue.of(variance.sqrt())


@dataclass(frozen=True, slots=True)
class PriceToMovingAverageRatio:
    """A composite: latest close divided by its moving average (doc 04 §4.2).

    Declares a dependency on a :class:`SimpleMovingAverage`; the engine resolves it.
    Demonstrates the dependency graph and propagates insufficiency: if the SMA is
    insufficient, so is the ratio.
    """

    sma: SimpleMovingAverage
    version: str = "1.0"

    @property
    def feature_id(self) -> FeatureId:
        return FeatureId(name=f"price_to_sma.{self.sma.window}", version=self.version)

    @property
    def dependencies(self) -> Sequence[FeatureId]:
        return (self.sma.feature_id,)

    def compute(self, symbol: Symbol, as_of: datetime, ctx: FeatureContext) -> FeatureValue:
        average = ctx.dependency(self.sma.feature_id, symbol, as_of)
        if not average.is_sufficient:
            return FeatureValue.insufficient()
        history = ctx.history(symbol, as_of)
        if not history:
            return FeatureValue.insufficient()
        return FeatureValue.of(history[-1].close / average.require())


@dataclass(frozen=True, slots=True)
class CrossSectionalRank:
    """A survivorship-free fractional rank of ``base`` across a universe as-of ``K``.

    Declares a dependency on the ``base`` feature and reads it for every instrument
    in the (explicitly supplied) universe, ranking the target instrument among the
    members with sufficient data. The rank is in ``[0, 1]`` (0 = lowest base value),
    with ties broken deterministically by symbol. Insufficient if the target's own
    base value is insufficient, or if it is the only sufficient member.

    The universe is passed explicitly here; resolving index membership *as-of* ``K``
    (survivorship-free, doc 02) is the deferred instrument-master work — this
    feature is already shaped to consume it.
    """

    base: FeatureId
    universe: Sequence[Symbol]
    name: str = "cross_sectional_rank"
    version: str = "1.0"

    def __post_init__(self) -> None:
        if not self.universe:
            raise ContractViolation("cross-sectional rank requires a non-empty universe")

    @property
    def feature_id(self) -> FeatureId:
        return FeatureId(name=f"{self.name}.{self.base.name}", version=self.version)

    @property
    def dependencies(self) -> Sequence[FeatureId]:
        return (self.base,)

    def compute(self, symbol: Symbol, as_of: datetime, ctx: FeatureContext) -> FeatureValue:
        own = ctx.dependency(self.base, symbol, as_of)
        if not own.is_sufficient:
            return FeatureValue.insufficient()
        sufficient: list[tuple[Decimal, str]] = []
        for member in self.universe:
            value = ctx.dependency(self.base, member, as_of)
            if value.is_sufficient:
                sufficient.append((value.require(), member.value))
        if len(sufficient) < 2:
            return FeatureValue.insufficient()
        # Deterministic order: by base value, then symbol. Fractional rank of the
        # target within the sufficient members.
        ordered = sorted(sufficient, key=lambda pair: (pair[0], pair[1]))
        position = ordered.index((own.require(), symbol.value))
        return FeatureValue.of(Decimal(position) / (len(ordered) - 1))
