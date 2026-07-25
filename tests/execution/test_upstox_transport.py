"""Tests for the concrete Upstox HTTP transport (Phase 4.5 Slice I; ADR-0006).

Every path is driven through a fake :class:`HttpClient` returning canned Upstox-shaped JSON,
so the mapping, OAuth, and error-classification logic is exercised with zero network. The
transport is also wired *under* the real :class:`UpstoxBroker` to prove the concrete seam
satisfies the port the adapter drives.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from algroww.execution.broker import Order
from algroww.execution.primitives import OrderSide
from algroww.execution.upstox import (
    TransportError,
    TransportFailure,
    UpstoxBroker,
    UpstoxTransport,
)
from algroww.execution.upstox_transport import (
    UpstoxCredentials,
    UpstoxHttpTransport,
    _form_value,
)
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.net.http import HttpError, HttpRequest, HttpResponse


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
    assert sent["is_amo"] is False


def test_place_order_defaults_to_a_regular_in_session_order() -> None:
    transport, client = _transport(
        [_json_response(200, {"status": "success", "data": {"order_id": "OID-2"}})]
    )
    order = Order(symbol=_ACME, side=OrderSide.BUY, quantity=1)

    transport.place_order(order, _AS_OF)

    body = client.requests[0].body
    assert body is not None
    sent = json.loads(body)
    # Without an explicit AMO request the order is a normal in-session order; is_amo stays False
    # so the standard live path is unchanged by the after-market capability.
    assert sent["is_amo"] is False


def test_place_order_marks_an_after_market_order_when_requested() -> None:
    transport, client = _transport(
        [_json_response(200, {"status": "success", "data": {"order_id": "OID-3"}})]
    )
    order = Order(symbol=_ACME, side=OrderSide.BUY, quantity=1)

    order_id = transport.place_order(order, _AS_OF, is_amo=True)

    assert order_id == "OID-3"
    body = client.requests[0].body
    assert body is not None
    sent = json.loads(body)
    # An after-market order is otherwise identical to a regular market order; only is_amo flips,
    # so the venue queues it for the next session's open instead of rejecting it off-hours.
    assert sent["is_amo"] is True
    assert sent["order_type"] == "MARKET"
    assert sent["transaction_type"] == "BUY"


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


def test_poll_fills_parses_a_string_exchange_timestamp_as_ist() -> None:
    trades = {
        "data": [
            {
                "order_id": "OID-3",
                "instrument_token": _ACME_KEY,
                "transaction_type": "BUY",
                "quantity": 2,
                "average_price": "100",
                "exchange_timestamp": "2024-03-01 14:30:00",
            }
        ]
    }
    transport, _ = _transport([_json_response(200, trades)])
    fills = transport.poll_fills(_AS_OF)
    # A naive IST wall-clock string is anchored to +05:30, not silently dropped to the poll time.
    assert fills[0].fill.fill_time == datetime(
        2024, 3, 1, 14, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))
    )


def test_poll_fills_falls_back_to_as_of_when_timestamp_absent() -> None:
    trades = {
        "data": [
            {
                "order_id": "OID-2",
                "tradingsymbol": "ACME",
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
            {"tradingsymbol": "BETA", "quantity": 0},
        ]
    }
    transport, _ = _transport([_json_response(200, payload)])

    positions = transport.positions()

    assert positions == {_ACME: 10}


def test_positions_resolve_a_held_row_by_tradingsymbol_when_no_token_is_injected() -> None:
    # A position in an instrument whose key was never injected still resolves through the
    # venue's ``tradingsymbol`` field (the fixed fallback), not silently dropped.
    payload = {"data": [{"tradingsymbol": "BETA", "quantity": 4}]}
    transport, _ = _transport([_json_response(200, payload)])

    positions = transport.positions()

    assert positions == {Symbol(value="BETA"): 4}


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


def test_refresh_token_with_pre_obtained_token_makes_no_http_call() -> None:
    # The bootstrap's "assembly performs no network I/O" guarantee depends on this: on the
    # pre-obtained-token path refresh_token must confirm the token in-process, never hitting
    # the token endpoint. An empty outcomes queue would raise on any send, so a clean return
    # with zero recorded requests pins the short-circuit.
    transport, client = _transport([], access_token="day-token", authorization_code=None)

    transport.refresh_token()

    assert client.requests == []


def test_authorization_code_exchange_requires_a_client_secret() -> None:
    # A default-constructed credentials object must not reach the token endpoint half-formed:
    # an empty api_secret on the code-exchange path is a fail-fast AUTH error at construction,
    # not a silent empty-secret POST that the venue would 401.
    with pytest.raises(TransportError) as caught:
        UpstoxCredentials(
            api_key="key",
            api_secret="",
            redirect_uri="https://app.example.com/callback",
            authorization_code="auth-code",
        )
    assert caught.value.failure is TransportFailure.AUTH


def test_pre_obtained_token_needs_no_client_secret() -> None:
    # The common operational path (a pre-obtained day token, no code) legitimately carries no
    # client secret; construction must succeed.
    credentials = UpstoxCredentials(
        api_key="key",
        api_secret="",
        redirect_uri="",
        access_token="day-token",
    )
    assert credentials.access_token == "day-token"


def test_form_values_serialise_the_wire_way_not_the_python_way() -> None:
    # Bools must encode as JSON-style true/false (not Python-cased True/False) and ints as
    # their decimal form, so any future non-string form payload is wire-correct.
    assert _form_value(True) == "true"
    assert _form_value(False) == "false"
    assert _form_value(7) == "7"
    assert _form_value("auth-code") == "auth-code"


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


def test_upstox_nested_error_code_is_surfaced_in_the_message() -> None:
    # Upstox reports errors as a list of objects, not a top-level string; the actionable code
    # and message must reach the raised error so an operator sees why the venue refused.
    body = {
        "status": "error",
        "errors": [{"errorCode": "UDAPI100058", "message": "Invalid token used"}],
    }
    transport, _ = _transport([_json_response(403, body)])
    with pytest.raises(TransportError) as caught:
        transport.place_order(Order(symbol=_ACME, side=OrderSide.BUY, quantity=1), _AS_OF)
    assert caught.value.failure is TransportFailure.AUTH
    assert "UDAPI100058" in str(caught.value)
    assert "Invalid token used" in str(caught.value)


def test_non_json_error_body_falls_back_to_a_raw_text_snippet() -> None:
    # A CDN/HTML block is not JSON; the raw text must still surface rather than a bare status.
    html = HttpResponse(status=403, body=b"<html><body>Forbidden by gateway</body></html>")
    transport, _ = _transport([html])
    with pytest.raises(TransportError) as caught:
        transport.positions()
    assert "Forbidden by gateway" in str(caught.value)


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
