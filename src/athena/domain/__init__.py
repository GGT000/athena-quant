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
    RejectedTarget,
)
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
from athena.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioConstructor,
    PortfolioEngine,
    TargetPortfolio,
    WeightedConstructor,
)
from athena.domain.risk import (
    KillSwitch,
    MaxPositionValueRule,
    MaxWeightRule,
    RiskDecision,
    RiskEngine,
    RiskRule,
    RiskState,
    RiskVerdict,
    RuleResult,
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
    "Intent",
    "KillSwitch",
    "MaxPositionValueRule",
    "MaxWeightRule",
    "Momentum",
    "MultiStrategyPortfolioEngine",
    "Observation",
    "PortfolioConstructor",
    "PortfolioEngine",
    "PriceToMovingAverageRatio",
    "RejectedTarget",
    "RiskDecision",
    "RiskEngine",
    "RiskRule",
    "RiskState",
    "RiskVerdict",
    "RollingVolatility",
    "RuleResult",
    "SimpleMovingAverage",
    "Strategy",
    "TargetPortfolio",
    "WeightedConstructor",
]
