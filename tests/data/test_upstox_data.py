"""Tests for the live Upstox market-data feed (Phase 4.5 Slice J; ADR-0006).

Driven through a fake :class:`HttpClient` returning canned Upstox candle JSON, so the
point-in-time mapping is exercised with zero network. The point-in-time behaviour is checked
against the *same* expectations the InMemoryMarketData contract holds, since both satisfy the
one MarketDataPort.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from athena.data.market_data import MarketDataPort
from athena.data.upstox_data import UpstoxMarketData
from athena.foundation.core.errors import ContractViolation, DataError
from athena.foundation.core.identifiers import Symbol
from athena.foundation.net.http import HttpError, HttpRequest, HttpResponse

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
    return UpstoxMarketData(
        _FakeHttpClient(outcome), {_ACME: _ACME_KEY}, access_token="day-token"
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
