"""Tests for the concrete Upstox HTTP transport (Phase 4.5 Slice I; ADR-0006).

Every path is driven through a fake :class:`HttpClient` returning canned Upstox-shaped JSON,
so the mapping, OAuth, and error-classification logic is exercised with zero network. The
transport is also wired *under* the real :class:`UpstoxBroker` to prove the concrete seam
satisfies the port the adapter drives.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from athena.execution.broker import Order
from athena.execution.primitives import OrderSide
from athena.execution.upstox import (
    TransportError,
    TransportFailure,
    UpstoxBroker,
    UpstoxTransport,
)
from athena.execution.upstox_transport import UpstoxCredentials, UpstoxHttpTransport
from athena.foundation.core.identifiers import Symbol
from athena.foundation.net.http import HttpError, HttpRequest, HttpResponse


class _FakeHttpClient:
    """A scripted HTTP client: replays queued responses, records requests."""

    def __init__(self, outcomes: Sequence[HttpResponse | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _json_response(status: int, payload: object) -> HttpResponse:
    return HttpResponse(status=status, body=json.dumps(payload).encode("utf-8"))


_ACME = Symbol(value="ACME")
_ACME_KEY = "NSE_EQ|INE000A01000"
_AS_OF = datetime(2024, 3, 1, 10, 0, tzinfo=UTC)


def _transport(
    outcomes: Sequence[HttpResponse | Exception],
    *,
    access_token: str | None = "day-token",
    authorization_code: str | None = None,
) -> tuple[UpstoxHttpTransport, _FakeHttpClient]:
    client = _FakeHttpClient(outcomes)
    credentials = UpstoxCredentials(
        api_key="key",
        api_secret="secret",
        redirect_uri="https://app.example.com/callback",
        access_token=access_token,
        authorization_code=authorization_code,
    )
    transport = UpstoxHttpTransport(client, credentials, {_ACME: _ACME_KEY})
    return transport, client


def test_concrete_transport_satisfies_the_upstox_transport_port() -> None:
    transport, _ = _transport([])
    port: UpstoxTransport = transport
    assert isinstance(port, UpstoxTransport)


def test_place_order_maps_body_and_returns_venue_order_id() -> None:
    transport, client = _transport(
        [_json_response(200, {"status": "success", "data": {"order_id": "OID-1"}})]
    )
    order = Order(symbol=_ACME, side=OrderSide.BUY, quantity=7)

    order_id = transport.place_order(order, _AS_OF)

    assert order_id == "OID-1"
    request = client.requests[0]
    assert request.url.endswith("/order/place")
    assert request.headers["Authorization"] == "Bearer day-token"
    assert request.body is not None
    sent = json.loads(request.body)
    assert sent["instrument_token"] == _ACME_KEY
    assert sent["transaction_type"] == "BUY"
    assert sent["quantity"] == 7
    assert sent["order_type"] == "MARKET"


def test_place_order_for_an_unknown_instrument_is_rejected() -> None:
    transport, _ = _transport([])
    order = Order(symbol=Symbol(value="UNKNOWN"), side=OrderSide.BUY, quantity=1)
    with pytest.raises(TransportError) as caught:
        transport.place_order(order, _AS_OF)
    assert caught.value.failure is TransportFailure.REJECTED


def test_poll_fills_maps_trades_to_venue_fills() -> None:
    trades = {
        "data": [
            {
                "order_id": "OID-1",
                "instrument_token": _ACME_KEY,
                "transaction_type": "BUY",
                "quantity": 7,
                "average_price": 101.25,
                "exchange_timestamp": 1_709_286_600_000,
            }
        ]
    }
    transport, _ = _transport([_json_response(200, trades)])

    fills = transport.poll_fills(_AS_OF)

    assert len(fills) == 1
    venue_fill = fills[0]
    assert venue_fill.order_id == "OID-1"
    assert venue_fill.fill.symbol == _ACME
    assert venue_fill.fill.side is OrderSide.BUY
    assert venue_fill.fill.quantity == 7
    assert venue_fill.fill.price == Decimal("101.25")
    assert venue_fill.fill.fill_time == datetime.fromtimestamp(1_709_286_600, tz=UTC)


def test_poll_fills_falls_back_to_as_of_when_timestamp_absent() -> None:
    trades = {
        "data": [
            {
                "order_id": "OID-2",
                "trading_symbol": "ACME",
                "transaction_type": "SELL",
                "quantity": 3,
                "average_price": "99.5",
            }
        ]
    }
    transport, _ = _transport([_json_response(200, trades)])
    fills = transport.poll_fills(_AS_OF)
    assert fills[0].fill.fill_time == _AS_OF
    assert fills[0].fill.side is OrderSide.SELL


def test_positions_skips_flat_holdings_and_resolves_symbols() -> None:
    payload = {
        "data": [
            {"instrument_token": _ACME_KEY, "quantity": 10},
            {"trading_symbol": "BETA", "quantity": 0},
        ]
    }
    transport, _ = _transport([_json_response(200, payload)])

    positions = transport.positions()

    assert positions == {_ACME: 10}


def test_refresh_token_exchanges_the_authorization_code() -> None:
    transport, client = _transport(
        [_json_response(200, {"access_token": "fresh-token"})],
        access_token=None,
        authorization_code="auth-code",
    )

    transport.refresh_token()

    request = client.requests[0]
    assert request.url.endswith("/login/authorization/token")
    assert request.body is not None
    assert b"grant_type=authorization_code" in request.body


def test_refresh_token_without_code_or_token_fails_auth() -> None:
    transport, _ = _transport([], access_token=None, authorization_code=None)
    with pytest.raises(TransportError) as caught:
        transport.refresh_token()
    assert caught.value.failure is TransportFailure.AUTH


def test_missing_access_token_on_authenticated_call_fails_auth() -> None:
    transport, _ = _transport([], access_token=None)
    with pytest.raises(TransportError) as caught:
        transport.positions()
    assert caught.value.failure is TransportFailure.AUTH


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, TransportFailure.AUTH),
        (403, TransportFailure.AUTH),
        (400, TransportFailure.REJECTED),
        (422, TransportFailure.REJECTED),
        (429, TransportFailure.UNAVAILABLE),
        (500, TransportFailure.UNAVAILABLE),
        (404, TransportFailure.UNAVAILABLE),
    ],
)
def test_http_status_is_classified_into_the_neutral_taxonomy(
    status: int, expected: TransportFailure
) -> None:
    transport, _ = _transport([_json_response(status, {"message": "nope"})])
    with pytest.raises(TransportError) as caught:
        transport.positions()
    assert caught.value.failure is expected


def test_transport_level_failure_is_unavailable() -> None:
    transport, _ = _transport([HttpError("connection refused")])
    with pytest.raises(TransportError) as caught:
        transport.positions()
    assert caught.value.failure is TransportFailure.UNAVAILABLE


def test_malformed_success_payload_is_unclassified_but_fail_safe() -> None:
    # A 2xx with the wrong shape is still a failure -> unclassified TransportError (halt).
    transport, _ = _transport([_json_response(200, {"data": {}})])
    with pytest.raises(TransportError) as caught:
        transport.place_order(Order(symbol=_ACME, side=OrderSide.BUY, quantity=1), _AS_OF)
    assert caught.value.failure is None


def test_broker_drives_the_concrete_transport_end_to_end() -> None:
    # The concrete transport under the real UpstoxBroker: submit -> poll -> settle, proving
    # the seam the adapter drives is satisfied by the concrete implementation.
    place = _json_response(200, {"data": {"order_id": "OID-9"}})
    trades = _json_response(
        200,
        {
            "data": [
                {
                    "order_id": "OID-9",
                    "instrument_token": _ACME_KEY,
                    "transaction_type": "BUY",
                    "quantity": 4,
                    "average_price": "100",
                }
            ]
        },
    )
    transport, _ = _transport([place, trades])
    broker = UpstoxBroker(transport)

    broker.submit(Order(symbol=_ACME, side=OrderSide.BUY, quantity=4), _AS_OF)
    assert broker.has_pending() is True

    fills = broker.execute_pending(_AS_OF)
    assert len(fills) == 1
    assert fills[0].symbol == _ACME
    assert broker.has_pending() is False
