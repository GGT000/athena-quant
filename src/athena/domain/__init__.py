"""athena.domain — the mode-agnostic research core (docs 03, 04).

See README.md and docs/01_SYSTEM_ARCHITECTURE.md.
"""

from __future__ import annotations

from athena.domain.allocation import (
    CapitalAllocation,
    EqualAllocation,
    FixedWeightAllocation,
)
from athena.domain.backtesting import (
    BacktestingEngine,
    BacktestResult,
    MultiStrategyBacktestingEngine,
)
from athena.domain.constraints import (
    ConstructionConstraint,
    InvestableUniverse,
    MaxHoldings,
    PositionValueCap,
)
from athena.domain.driving import RejectedTarget
from athena.domain.features import (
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
from athena.domain.live import (
    LiveClock,
    LiveRuntime,
    MultiStrategyLiveRuntime,
    TickReport,
)
from athena.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioConstructor,
    PortfolioEngine,
    TargetPortfolio,
    WeightedConstructor,
)
from athena.domain.risk import (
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
from athena.domain.strategy import (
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
