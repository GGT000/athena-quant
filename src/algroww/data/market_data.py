"""The point-in-time market-data port and an in-memory reference provider (doc 02).

This is the seam that designs lookahead *out* of the platform. Historical access is
parameterised by an **as-of knowledge time** ``K``: a query can only see facts that were
knowable by ``K`` (doc 02 §4). The Backtesting Engine binds ``K`` to its simulated clock
(doc 03 §4.1), so a strategy driven through this port *cannot express* a query that reads
the future — the contract simply does not permit it. Defaulting to "latest" is the
lookahead trap, so there is no latest-without-as-of research affordance here.

Only the minimum needed by the Phase-1 research core is defined: daily bars, a
point-in-time lookup, a point-in-time history window (for the Feature Engine), and a
next-open lookup for the fill-at-next-open convention. The full Data Engine (instrument
master, corporate actions, calendar, multi-provider reconciliation — doc 02 §5) is
deferred; this port is the stable shape they will serve.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

from algroww.foundation.core.errors import ContractViolation, DataError
from algroww.foundation.core.identifiers import Symbol


def _require_aware(moment: datetime, argument: str) -> datetime:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ContractViolation(f"{argument} must be timezone-aware")
    return moment


@dataclass(frozen=True, slots=True)
class Bar:
    """A single daily OHLCV bar for one instrument (doc 02).

    Carries both time axes that a point-in-time query needs (doc 02 §4.1): the
    *event time* the bar describes (its session, bounded by ``open_time`` and
    ``close_time``) and the *knowledge time* at which the completed bar could be
    known — the session close. A future or later-corrected bar therefore has a
    knowledge time greater than a decision instant ``K`` and is invisible at ``K``.

    Prices are :class:`~decimal.Decimal` because they are money: binary floats
    would make fills and costs non-reproducible across machines.
    """

    symbol: Symbol
    session: date
    open_time: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int

    def __post_init__(self) -> None:
        _require_aware(self.open_time, "open_time")
        _require_aware(self.close_time, "close_time")
        if self.close_time <= self.open_time:
            raise ContractViolation("close_time must be after open_time")
        if self.high < self.low:
            raise ContractViolation("high must be >= low")
        if self.volume < 0:
            raise ContractViolation("volume must be non-negative")
        for name in ("open", "high", "low", "close"):
            price = getattr(self, name)
            if not isinstance(price, Decimal):
                raise ContractViolation(f"{name} must be a Decimal")
            if price <= 0:
                raise ContractViolation(f"{name} must be positive")

    @property
    def knowledge_time(self) -> datetime:
        """When the completed bar could first be known — the session close."""
        return self.close_time


@dataclass(frozen=True, slots=True)
class ExecutionQuote:
    """The earliest knowable price of a future session — its opening print.

    Returned by :meth:`MarketDataPort.first_open_after` and used only at execution
    time to price a fill. It exposes the *open* of the next session and nothing
    else (never that session's high/low/close), so it carries no decision-relevant
    lookahead.
    """

    at: datetime
    price: Decimal


class MarketDataPort(Protocol):
    """Provider-agnostic, point-in-time market-data access (doc 02 §5.1).

    The port the Feature Engine and Backtesting Engine depend on. Implementations
    must be deterministic: the same query with the same as-of time always returns
    the same result.
    """

    def bar_as_of(self, symbol: Symbol, as_of: datetime) -> Bar | None:
        """The most recent bar for ``symbol`` knowable at ``as_of``.

        Returns the bar with the greatest session whose ``knowledge_time`` is
        ``<= as_of``; ``None`` if nothing is knowable yet. Never returns a bar
        dated after ``as_of`` — that is the anti-lookahead guarantee.
        """
        ...

    def history_as_of(self, symbol: Symbol, as_of: datetime) -> Sequence[Bar]:
        """Every bar for ``symbol`` knowable at ``as_of``, in ascending session order.

        The point-in-time *window* query the Feature Engine needs to compute
        rolling statistics (moving averages, volatility, momentum) without ever
        seeing a bar whose ``knowledge_time`` exceeds ``as_of``. The last element,
        when present, equals :meth:`bar_as_of`. An empty sequence means nothing is
        knowable yet — features must treat that as insufficient data, never fill it.
        """
        ...

    def first_open_after(self, symbol: Symbol, moment: datetime) -> ExecutionQuote | None:
        """The opening print of the first session that opens strictly after ``moment``.

        The next feasible fill opportunity for an order decided at ``moment``
        (doc 03 §4.2 decision/execution separation). ``None`` if no such session
        exists within the known data.
        """


class InMemoryMarketData:
    """An in-memory, fixture-backed :class:`MarketDataPort` (reference provider).

    The backtest-mode data adapter for tests and the Phase-1 slice: it satisfies
    the point-in-time contract over a fixed set of bars, with no ingestion,
    storage, or corporate-action machinery. Bars are indexed per symbol and kept
    in a stable session order so every query is deterministic.
    """

    def __init__(self, bars: Iterable[Bar]) -> None:
        by_symbol: dict[Symbol, list[Bar]] = {}
        for bar in bars:
            by_symbol.setdefault(bar.symbol, []).append(bar)
        for symbol, series in by_symbol.items():
            series.sort(key=lambda b: b.session)
            sessions = [b.session for b in series]
            if len(set(sessions)) != len(sessions):
                raise DataError(f"duplicate session bar for {symbol}")
        self._by_symbol = by_symbol

    def bar_as_of(self, symbol: Symbol, as_of: datetime) -> Bar | None:
        _require_aware(as_of, "as_of")
        latest: Bar | None = None
        for bar in self._by_symbol.get(symbol, ()):
            if bar.knowledge_time <= as_of:
                latest = bar  # series is session-sorted, so the last match is the latest
            else:
                break
        return latest

    def history_as_of(self, symbol: Symbol, as_of: datetime) -> Sequence[Bar]:
        _require_aware(as_of, "as_of")
        knowable: list[Bar] = []
        for bar in self._by_symbol.get(symbol, ()):
            if bar.knowledge_time <= as_of:
                knowable.append(bar)  # session-sorted, so this stays ascending
            else:
                break
        return tuple(knowable)

    def first_open_after(self, symbol: Symbol, moment: datetime) -> ExecutionQuote | None:
        _require_aware(moment, "moment")
        for bar in self._by_symbol.get(symbol, ()):
            if bar.open_time > moment:
                return ExecutionQuote(at=bar.open_time, price=bar.open)
        return None
