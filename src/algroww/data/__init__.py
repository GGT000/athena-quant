"""algroww.data — provider-agnostic, point-in-time market data (doc 02).

See README.md and docs/02_DATA_ARCHITECTURE.md.
"""

from __future__ import annotations

from algroww.data.market_data import (
    Bar,
    ExecutionQuote,
    InMemoryMarketData,
    MarketDataPort,
)

__all__ = [
    "Bar",
    "ExecutionQuote",
    "InMemoryMarketData",
    "MarketDataPort",
]

