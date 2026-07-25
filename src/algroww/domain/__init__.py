"""algroww.domain — the mode-agnostic research core (docs 03, 04).

See README.md and docs/01_SYSTEM_ARCHITECTURE.md.
"""

from __future__ import annotations

from algroww.domain.allocation import (
    CapitalAllocation,
    EqualAllocation,
    FixedWeightAllocation,
)
from algroww.domain.backtesting import (
    BacktestingEngine,
    BacktestResult,
    MultiStrategyBacktestingEngine,
)
from algroww.domain.constraints import (
    ConstructionConstraint,
    InvestableUniverse,
    MaxHoldings,
    PositionValueCap,
)
from algroww.domain.driving import RejectedTarget
from algroww.domain.features import (
    CrossSectionalRank,
    Feature,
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
from algroww.domain.live import (
    LiveClock,
    LiveRuntime,
    MultiStrategyLiveRuntime,
    TickReport,
)
from algroww.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioConstructor,
    PortfolioEngine,
    TargetPortfolio,
    WeightedConstructor,
)
from algroww.domain.risk import (
    GrossExposureRule,
    KillSwitch,
    MaxPositionValueRule,
    MaxWeightRule,
    RiskDecision,
    RiskEngine,
    RiskRule,
    RiskState,
    RiskVerdict,
    RuleResult,
    SectorConcentrationRule,
)
from algroww.domain.strategy import (
    BuyAndHoldStrategy,
    FeatureThresholdStrategy,
    Intent,
    Observation,
    Strategy,
)

__all__ = [
    "BacktestResult",
    "BacktestingEngine",
    "BuyAndHoldStrategy",
    "CapitalAllocation",
    "ConstructionConstraint",
    "CrossSectionalRank",
    "EqualAllocation",
    "Feature",
    "FeatureContext",
    "FeatureEngine",
    "FeatureId",
    "FeatureRegistry",
    "FeatureThresholdStrategy",
    "FeatureValue",
    "FixedWeightAllocation",
    "GrossExposureRule",
    "Intent",
    "InvestableUniverse",
    "KillSwitch",
    "LiveClock",
    "LiveRuntime",
    "MaxHoldings",
    "MaxPositionValueRule",
    "MaxWeightRule",
    "Momentum",
    "MultiStrategyBacktestingEngine",
    "MultiStrategyLiveRuntime",
    "MultiStrategyPortfolioEngine",
    "Observation",
    "PortfolioConstructor",
    "PortfolioEngine",
    "PositionValueCap",
    "PriceToMovingAverageRatio",
    "RejectedTarget",
    "RiskDecision",
    "RiskEngine",
    "RiskRule",
    "RiskState",
    "RiskVerdict",
    "RollingVolatility",
    "RuleResult",
    "SectorConcentrationRule",
    "SimpleMovingAverage",
    "Strategy",
    "TargetPortfolio",
    "TickReport",
    "WeightedConstructor",
]
