"""athena.domain — the mode-agnostic research core (docs 03, 04).

See README.md and docs/01_SYSTEM_ARCHITECTURE.md.
"""

from __future__ import annotations

from athena.domain.backtesting import BacktestingEngine, BacktestResult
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
    "Observation",
    "Strategy",
]
