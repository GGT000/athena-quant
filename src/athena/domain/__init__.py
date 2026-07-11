"""athena.domain — the mode-agnostic research core (docs 03, 04).

See README.md and docs/01_SYSTEM_ARCHITECTURE.md.
"""

from __future__ import annotations

from athena.domain.backtesting import (
    BacktestingEngine,
    BacktestResult,
    RejectedTarget,
)
from athena.domain.portfolio import (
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
    Intent,
    Observation,
    Strategy,
)

__all__ = [
    "BacktestResult",
    "BacktestingEngine",
    "BuyAndHoldStrategy",
    "Intent",
    "KillSwitch",
    "MaxPositionValueRule",
    "MaxWeightRule",
    "Observation",
    "PortfolioConstructor",
    "PortfolioEngine",
    "RejectedTarget",
    "RiskDecision",
    "RiskEngine",
    "RiskRule",
    "RiskState",
    "RiskVerdict",
    "RuleResult",
    "Strategy",
    "TargetPortfolio",
    "WeightedConstructor",
]
