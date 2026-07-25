"""Tests for the live Upstox market-data feed (Phase 4.5 Slice J; ADR-0006).

Driven through a fake :class:`HttpClient` returning canned Upstox candle JSON, so the
point-in-time mapping is exercised with zero network. The point-in-time behaviour is checked
against the *same* expectations the InMemoryMarketData contract holds, since both satisfy the
one MarketDataPort.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from algroww.data.market_data import MarketDataPort
from algroww.data.upstox_data import UpstoxMarketData
from algroww.foundation.core.errors import ContractViolation, DataError
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.net.http import HttpError, HttpRequest, HttpResponse

_IST = timezone(timedelta(hours=5, minutes=30))
_ACME = Symbol(value="ACME")
_ACME_KEY = "NSE_EQ|INE000A01000"


class _FakeHttpClient:
    """Replays one canned response for every candle request; records requests."""

    def __init__(self, outcome: HttpResponse | Exception) -> None:
        self._outcome = outcome
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def _candles_response(rows: Sequence[Sequence[object]]) -> HttpResponse:
    payload = {"status": "success", "data": {"candles": list(rows)}}
    return HttpResponse(status=200, body=json.dumps(payload).encode("utf-8"))


def _feed(outcome: HttpResponse | Exception) -> UpstoxMarketData:
    # A bounded history_start keeps a single fetch window for the 2024 fixtures, so these
    # tests exercise the mapping without the multi-window chunking (covered separately).
    return UpstoxMarketData(
        _FakeHttpClient(outcome),
        {_ACME: _ACME_KEY},
        access_token="day-token",
        history_start=date(2024, 1, 1),
    )


# Two completed daily sessions, newest-first as Upstox reports them.
_CANDLES = [
    ["2024-03-05T00:00:00+05:30", 102, 106, 101, 105, 2000],
    ["2024-03-04T00:00:00+05:30", 100, 103, 99, 102, 1500],
]


def test_feed_satisfies_the_market_data_port() -> None:
    feed: MarketDataPort = _feed(_candles_response(_CANDLES))
    # Structural conformance is checked statically by the annotation; exercise a call.
    bars = feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))
    assert len(bars) == 2


def test_history_is_ascending_and_maps_ohlcv_to_decimals() -> None:
    feed = _feed(_candles_response(_CANDLES))
    as_of = datetime(2024, 3, 6, tzinfo=_IST)

    bars = feed.history_as_of(_ACME, as_of)

    assert [bar.session.isoformat() for bar in bars] == ["2024-03-04", "2024-03-05"]
    first = bars[0]
    assert first.open == Decimal("100")
    assert first.close == Decimal("102")
    assert first.volume == 1500
    assert first.close_time == datetime(2024, 3, 4, 15, 30, tzinfo=_IST)
    assert first.open_time == datetime(2024, 3, 4, 9, 15, tzinfo=_IST)


def test_point_in_time_filter_hides_a_bar_not_yet_closed() -> None:
    feed = _feed(_candles_response(_CANDLES))
    # As of 2024-03-05 12:00 IST the 05 Mar session (closes 15:30) is not yet knowable.
    as_of = datetime(2024, 3, 5, 12, 0, tzinfo=_IST)

    bars = feed.history_as_of(_ACME, as_of)
    latest = feed.bar_as_of(_ACME, as_of)

    assert [bar.session.isoformat() for bar in bars] == ["2024-03-04"]
    assert latest is not None
    assert latest.session.isoformat() == "2024-03-04"


def test_bar_as_of_returns_none_before_any_session_closes() -> None:
    feed = _feed(_candles_response(_CANDLES))
    as_of = datetime(2024, 3, 4, 9, 0, tzinfo=_IST)  # before the first close
    assert feed.bar_as_of(_ACME, as_of) is None
    assert feed.history_as_of(_ACME, as_of) == ()


def test_first_open_after_returns_the_next_session_open() -> None:
    feed = _feed(_candles_response(_CANDLES))
    # A decision at the 04 Mar close fills at the 05 Mar open.
    moment = datetime(2024, 3, 4, 15, 30, tzinfo=_IST)

    quote = feed.first_open_after(_ACME, moment)

    assert quote is not None
    assert quote.at == datetime(2024, 3, 5, 9, 15, tzinfo=_IST)
    assert quote.price == Decimal("102")


def test_first_open_after_is_none_when_no_later_session_is_known() -> None:
    feed = _feed(_candles_response(_CANDLES))
    moment = datetime(2024, 3, 5, 15, 30, tzinfo=_IST)  # after the last known open
    assert feed.first_open_after(_ACME, moment) is None


def test_request_targets_the_daily_candle_endpoint_with_encoded_key() -> None:
    feed = _feed(_candles_response(_CANDLES))
    feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))
    # The instrument key's reserved | and : are percent-encoded in the path segment.
    url = _feed_request_url(feed)
    assert "/historical-candle/" in url
    assert "NSE_EQ%7CINE000A01000" in url
    assert "/day/" in url


def test_request_carries_the_bearer_access_token_not_a_masked_literal() -> None:
    # Pins the real Authorization value against a regression to a stubbed/masked literal: the
    # header must be "Bearer <token>", never the six-asterisk display mask. A masked literal would
    # 401 on the first live call (the unit path never reaches the venue, so only this assertion
    # catches it). Asserted by construction from the token, not a hardcoded string.
    feed = _feed(_candles_response(_CANDLES))
    feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))
    client = feed._http
    assert isinstance(client, _FakeHttpClient)
    authorization = client.requests[0].headers["Authorization"]
    assert authorization == "Bearer day-token"
    assert authorization.startswith("Bearer ")
    assert "day-token" in authorization


def _feed_request_url(feed: UpstoxMarketData) -> str:
    client = feed._http  # the fake, for request inspection
    assert isinstance(client, _FakeHttpClient)
    return client.requests[0].url


def test_unknown_instrument_is_a_data_error() -> None:
    feed = _feed(_candles_response(_CANDLES))
    with pytest.raises(DataError):
        feed.history_as_of(Symbol(value="UNKNOWN"), datetime(2024, 3, 6, tzinfo=_IST))


def test_transport_failure_becomes_a_data_error() -> None:
    feed = _feed(HttpError("connection refused"))
    with pytest.raises(DataError):
        feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))


def test_http_error_status_becomes_a_data_error() -> None:
    feed = _feed(HttpResponse(status=500, body=b"boom"))
    with pytest.raises(DataError):
        feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))


def test_malformed_candle_is_a_data_error_not_a_contract_violation() -> None:
    # A crossed high/low would trip a Bar invariant; the feed surfaces it as DataError.
    bad = _candles_response([["2024-03-04T00:00:00+05:30", 100, 90, 99, 102, 1500]])
    feed = _feed(bad)
    with pytest.raises(DataError):
        feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))


def test_naive_as_of_is_rejected() -> None:
    feed = _feed(_candles_response(_CANDLES))
    with pytest.raises(ContractViolation):
        feed.history_as_of(_ACME, datetime(2024, 3, 6))  # intentionally naive


class _WindowingHttpClient:
    """A fake venue returning only the canned candles inside each request's date window.

    Mirrors how the live day endpoint answers a bounded query: the adapter splits a wide span
    into windows, and each response carries only the sessions in that window — so concatenation
    yields no duplicates and the chunking is exercised realistically.
    """

    def __init__(self, rows: Sequence[Sequence[object]]) -> None:
        self._rows = rows
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        # The path ends in .../day/{to_date}/{from_date}.
        segments = request.url.split("?")[0].split("/")
        to_date = date.fromisoformat(segments[-2])
        from_date = date.fromisoformat(segments[-1])
        in_window = [
            row
            for row in self._rows
            if from_date <= date.fromisoformat(str(row[0])[:10]) <= to_date
        ]
        payload = {"status": "success", "data": {"candles": list(in_window)}}
        return HttpResponse(status=200, body=json.dumps(payload).encode("utf-8"))


def test_a_wide_history_span_is_fetched_in_windows_and_concatenated() -> None:
    # Two sessions almost three years apart force the span past the ~1-year venue cap, so the
    # adapter must issue several windowed requests and stitch them back together in order.
    rows = [
        ["2021-06-01T00:00:00+05:30", 10, 11, 9, 10, 100],
        ["2024-03-04T00:00:00+05:30", 100, 103, 99, 102, 1500],
    ]
    client = _WindowingHttpClient(rows)
    feed = UpstoxMarketData(
        client,
        {_ACME: _ACME_KEY},
        access_token="day-token",
        history_start=date(2020, 1, 1),
    )

    bars = feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))

    assert len(client.requests) > 1  # the span was split, not sent as one rejected request
    assert [bar.session.isoformat() for bar in bars] == ["2021-06-01", "2024-03-04"]


def test_each_history_window_stays_within_the_venue_day_range_cap() -> None:
    client = _WindowingHttpClient([])
    feed = UpstoxMarketData(
        client,
        {_ACME: _ACME_KEY},
        access_token="day-token",
        history_start=date(2015, 1, 1),
    )

    feed.history_as_of(_ACME, datetime(2024, 3, 6, tzinfo=_IST))

    for request in client.requests:
        segments = request.url.split("?")[0].split("/")
        to_date = date.fromisoformat(segments[-2])
        from_date = date.fromisoformat(segments[-1])
        assert (to_date - from_date) <= timedelta(days=300)
