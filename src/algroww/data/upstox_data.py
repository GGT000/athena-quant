"""The live Upstox market-data feed: a point-in-time MarketDataPort over REST (ADR-0006).

Phase 1 shipped only :class:`~algroww.data.market_data.InMemoryMarketData`, a fixture-backed
provider. A paper/live session needs a *real* data edge behind the **same** point-in-time
contract, so research/production parity holds (doc 01 §10): the strategy core cannot tell
whether its bars came from a fixture or from Upstox. Doc 02 §2 names Upstox as the live data
source; this is that adapter.

**Daily bars over REST, not a stream (ADR-0006).** The
:class:`~algroww.data.market_data.MarketDataPort`
is a daily-bar, point-in-time *pull* contract, and a daily-rebalance strategy decides on the
close and fills at the next open (doc 03 §4.2). This adapter therefore serves **completed
daily candles** fetched over Upstox's historical-candle REST API, applying the identical
anti-lookahead filter :class:`InMemoryMarketData` does — a bar is visible only once its
``knowledge_time`` (the session close) is ``<= as_of``, so an in-progress or future session
can never leak into a decision. Intraday/WebSocket streaming (doc 02 §2) is a deliberately
deferred later-phase concern; a daily REST feed satisfies the existing contract without
reshaping it, which is exactly how v1 narrowness is confined to *implementation*, never to a
contract (doc 02 §3).

**Unverified-against-live-API (honest disclosure, ADR-0006).** As with the broker transport,
the Upstox historical-candle endpoint path and candle-array layout below follow the published
v2 API but are **not** exercised against the live venue from here. They are isolated to this
module and flagged for verification before real-money use. All network I/O passes through the
injected :class:`~algroww.foundation.net.http.HttpClient` seam, so the point-in-time mapping is
unit-tested with a fake client and zero network. Symbol -> instrument-key resolution is an
injected mapping (the instrument master is a deferred Data-Engine concern, doc 02).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from algroww.data.market_data import Bar, ExecutionQuote
from algroww.foundation.core.errors import ContractViolation, DataError
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.net.http import HttpClient, HttpError, HttpMethod, HttpRequest

#: The Upstox v2 API root (configurable so a sandbox host can be substituted).
DEFAULT_BASE_URL = "https://api.upstox.com/v2"

#: NSE regular-session bounds in IST. The daily candle carries only a session date; the
#: bar's event-time window (open/close) is reconstructed from these official session hours,
#: and the close is the bar's ``knowledge_time`` (doc 02 §4.1). A full trading calendar
#: (holidays, special sessions, muhurat) is a deferred Data-Engine concern (doc 02).
_IST = timezone(timedelta(hours=5, minutes=30))
_SESSION_OPEN = time(9, 15)
_SESSION_CLOSE = time(15, 30)

#: The earliest session a history fetch reaches back to when none is configured. Wide enough
#: to cover any realistic backtest-aligned live universe; the point-in-time filter trims it.
_DEFAULT_HISTORY_START = date(2000, 1, 1)

#: Forward buffer (calendar days) for :meth:`first_open_after`: to find the *next* session's
#: open after a decision instant, the fetch must reach a few days past it to span a weekend
#: plus a holiday. The filter then selects the first session that opens strictly after.
_NEXT_SESSION_LOOKAHEAD_DAYS = 10

#: Upstox's day-interval history endpoint rejects a date range wider than roughly one year
#: (error ``UDAPI1148`` "Invalid date range"), so a longer span is fetched in windows no
#: wider than this and concatenated. Held conservatively below a calendar year to stay clear
#: of the exact boundary, which the venue does not publish precisely. Verified against the
#: live endpoint (ADR-0006): a 26-year single request 400s; a 300-day request succeeds. A
#: caller that wants few round-trips per query should bound ``history_start`` accordingly,
#: since a very old start means many windows.
_MAX_DAY_CANDLE_WINDOW = timedelta(days=300)


class UpstoxMarketData:
    """A live :class:`~algroww.data.market_data.MarketDataPort` backed by Upstox daily candles.

    Stateless per query: each method fetches the relevant window through the HTTP seam, maps
    the candles to :class:`~algroww.data.market_data.Bar`s, and applies the point-in-time
    filter, so the same query against the same venue state is deterministic. It owns no
    caching or ingestion (that is the Data Engine's job, doc 02); it is the thin live edge.
    """

    def __init__(
        self,
        http_client: HttpClient,
        instrument_keys: Mapping[Symbol, str],
        *,
        access_token: str,
        base_url: str = DEFAULT_BASE_URL,
        history_start: date = _DEFAULT_HISTORY_START,
    ) -> None:
        self._http = http_client
        self._instrument_keys = dict(instrument_keys)
        self._access_token = access_token
        self._base_url = base_url.rstrip("/")
        self._history_start = history_start

    # --- MarketDataPort ---------------------------------------------------
    def bar_as_of(self, symbol: Symbol, as_of: datetime) -> Bar | None:
        """The most recent bar for ``symbol`` knowable at ``as_of`` (or ``None``)."""
        _require_aware(as_of, "as_of")
        knowable = self._knowable_bars(symbol, as_of)
        return knowable[-1] if knowable else None

    def history_as_of(self, symbol: Symbol, as_of: datetime) -> Sequence[Bar]:
        """Every bar for ``symbol`` knowable at ``as_of``, in ascending session order."""
        _require_aware(as_of, "as_of")
        return self._knowable_bars(symbol, as_of)

    def first_open_after(self, symbol: Symbol, moment: datetime) -> ExecutionQuote | None:
        """The opening print of the first session that opens strictly after ``moment``."""
        _require_aware(moment, "moment")
        to_date = moment.date() + timedelta(days=_NEXT_SESSION_LOOKAHEAD_DAYS)
        bars = self._load_bars(symbol, self._history_start, to_date)
        for bar in bars:
            if bar.open_time > moment:
                return ExecutionQuote(at=bar.open_time, price=bar.open)
        return None

    # --- Fetch + point-in-time mapping ------------------------------------
    def _knowable_bars(self, symbol: Symbol, as_of: datetime) -> tuple[Bar, ...]:
        bars = self._load_bars(symbol, self._history_start, as_of.date())
        # The anti-lookahead filter, identical to InMemoryMarketData: a bar is visible only
        # once its knowledge_time (session close) is at or before the decision instant.
        return tuple(bar for bar in bars if bar.knowledge_time <= as_of)

    def _load_bars(self, symbol: Symbol, from_date: date, to_date: date) -> tuple[Bar, ...]:
        instrument_key = self._instrument_keys.get(symbol)
        if instrument_key is None:
            raise DataError(f"no Upstox instrument key configured for {symbol.value}")
        # A day-interval range wider than ~1 year is rejected by the venue (UDAPI1148), so the
        # span is fetched in <=_MAX_DAY_CANDLE_WINDOW windows and concatenated. Windows are
        # non-overlapping, so no bar is fetched twice and the duplicate guard stays meaningful.
        candles: list[object] = []
        for window_from, window_to in _day_windows(from_date, to_date):
            payload = self._get_candles(instrument_key, window_from, window_to)
            candles.extend(_candles(payload))
        bars = [self._bar_from_candle(symbol, candle) for candle in candles]
        bars.sort(key=lambda bar: bar.session)
        _reject_duplicate_sessions(bars, symbol)
        return tuple(bars)

    def _get_candles(self, instrument_key: str, from_date: date, to_date: date) -> object:
        # The instrument key contains reserved characters (| and :) that must be encoded
        # inside a path segment. The endpoint shape is unverified against live Upstox.
        encoded_key = quote(instrument_key, safe="")
        path = f"/historical-candle/{encoded_key}/day/{to_date.isoformat()}/{from_date.isoformat()}"
        request = HttpRequest(
            method=HttpMethod.GET,
            url=f"{self._base_url}{path}",
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self._access_token}",
            },
        )
        try:
            response = self._http.send(request)
        except HttpError as exc:
            raise DataError(f"live market data unavailable: {exc}") from exc
        if not response.is_success:
            raise DataError(f"live market data request failed: HTTP {response.status}")
        try:
            return response.json()
        except json.JSONDecodeError as exc:
            raise DataError(f"malformed market-data JSON from venue: {exc}") from exc

    def _bar_from_candle(self, symbol: Symbol, candle: object) -> Bar:
        values = _candle_values(candle)
        session = _parse_session(values[0])
        open_time = datetime.combine(session, _SESSION_OPEN, tzinfo=_IST)
        close_time = datetime.combine(session, _SESSION_CLOSE, tzinfo=_IST)
        try:
            return Bar(
                symbol=symbol,
                session=session,
                open_time=open_time,
                close_time=close_time,
                open=_decimal(values[1], "open"),
                high=_decimal(values[2], "high"),
                low=_decimal(values[3], "low"),
                close=_decimal(values[4], "close"),
                volume=_volume(values[5]),
            )
        except ContractViolation as exc:
            # A candle that violates a Bar invariant (crossed high/low, non-positive price)
            # is malformed *data*, surfaced as DataError rather than a programming fault.
            raise DataError(f"malformed candle for {symbol.value}: {exc}") from exc


# --- Module-level parsing helpers (DataError on a malformed payload) -------
def _day_windows(from_date: date, to_date: date) -> list[tuple[date, date]]:
    """Split ``[from_date, to_date]`` into inclusive, non-overlapping windows, oldest first.

    Each window is at most :data:`_MAX_DAY_CANDLE_WINDOW` wide so the venue's day-interval
    range cap is never exceeded. An empty list when ``from_date`` is after ``to_date``.
    """
    windows: list[tuple[date, date]] = []
    start = from_date
    while start <= to_date:
        end = min(start + _MAX_DAY_CANDLE_WINDOW, to_date)
        windows.append((start, end))
        start = end + timedelta(days=1)
    return windows


def _require_aware(moment: datetime, argument: str) -> None:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ContractViolation(f"{argument} must be timezone-aware")


def _candles(payload: object) -> Sequence[object]:
    if not isinstance(payload, Mapping):
        raise DataError("market-data response is not a JSON object")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise DataError("market-data response has no 'data' object")
    candles = data.get("candles")
    if not isinstance(candles, Sequence) or isinstance(candles, str | bytes):
        raise DataError("market-data response has no 'candles' list")
    return candles


def _candle_values(candle: object) -> Sequence[object]:
    if not isinstance(candle, Sequence) or isinstance(candle, str | bytes):
        raise DataError("candle is not an array")
    if len(candle) < 6:
        raise DataError("candle array is too short (need timestamp + OHLCV)")
    return candle


def _parse_session(raw: object) -> date:
    if not isinstance(raw, str) or len(raw) < 10:
        raise DataError(f"un-parseable candle timestamp {raw!r}")
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise DataError(f"un-parseable candle date {raw!r}: {exc}") from exc


def _decimal(raw: object, field: str) -> Decimal:
    if not isinstance(raw, int | float | str) or isinstance(raw, bool):
        raise DataError(f"non-numeric {field} in candle: {raw!r}")
    try:
        # str() first so a float is read via its shortest round-trippable repr, keeping
        # prices reproducible across machines (doc 02 money-as-Decimal).
        return Decimal(str(raw))
    except InvalidOperation as exc:
        raise DataError(f"un-parseable {field} in candle: {raw!r}") from exc


def _volume(raw: object) -> int:
    if isinstance(raw, bool):
        raise DataError(f"non-integer volume in candle: {raw!r}")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, str):
        try:
            return int(raw)
        except ValueError as exc:
            raise DataError(f"un-parseable volume in candle: {raw!r}") from exc
    raise DataError(f"non-integer volume in candle: {raw!r}")


def _reject_duplicate_sessions(bars: Sequence[Bar], symbol: Symbol) -> None:
    sessions = [bar.session for bar in bars]
    if len(set(sessions)) != len(sessions):
        raise DataError(f"duplicate session candle for {symbol.value}")
