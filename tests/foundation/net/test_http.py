"""Tests for the foundation HTTP-client seam (ADR-0006)."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Mapping, Sequence

import pytest

from algroww.foundation.net.http import (
    DEFAULT_USER_AGENT,
    HttpClient,
    HttpError,
    HttpMethod,
    HttpRequest,
    HttpResponse,
    UrllibHttpClient,
)


class FakeHttpClient:
    """A scripted :class:`HttpClient` for zero-network tests.

    Records every request it is handed and replays a queue of pre-built outcomes: an
    :class:`HttpResponse` is returned, an exception instance is raised. This is the seam
    that lets the Upstox transport and data feed be exercised deterministically without a
    socket or credential (ADR-0006).
    """

    def __init__(self, outcomes: Sequence[HttpResponse | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self._outcomes:
            raise AssertionError("FakeHttpClient received an unexpected extra request")
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_fake_http_client_satisfies_the_port() -> None:
    # Structural conformance is checked statically by the annotation; exercise the call.
    client: HttpClient = FakeHttpClient([HttpResponse(status=200)])
    assert client.send(HttpRequest(method=HttpMethod.GET, url="u")).status == 200


def test_request_appends_encoded_query_to_a_bare_url() -> None:
    request = HttpRequest(
        method=HttpMethod.GET,
        url="https://api.example.com/candles",
        query={"symbol": "NSE:ACME", "interval": "day"},
    )
    full = request.full_url()
    assert full.startswith("https://api.example.com/candles?")
    assert "symbol=NSE%3AACME" in full
    assert "interval=day" in full


def test_request_appends_query_with_ampersand_when_url_already_has_one() -> None:
    request = HttpRequest(
        method=HttpMethod.GET,
        url="https://api.example.com/x?a=1",
        query={"b": "2"},
    )
    assert request.full_url() == "https://api.example.com/x?a=1&b=2"


def test_request_without_query_is_left_untouched() -> None:
    request = HttpRequest(method=HttpMethod.GET, url="https://api.example.com/x")
    assert request.full_url() == "https://api.example.com/x"


def test_request_headers_and_query_are_immutable_after_construction() -> None:
    headers = {"Authorization": "Bearer t"}
    request = HttpRequest(method=HttpMethod.GET, url="u", headers=headers)
    headers["Authorization"] = "tampered"
    # The request captured a copy; mutating the source mapping does not reach it.
    assert request.headers["Authorization"] == "Bearer t"
    with pytest.raises(TypeError):
        request.headers["x"] = "y"  # type: ignore[index]


def test_response_success_flag_and_text() -> None:
    ok = HttpResponse(status=204)
    assert ok.is_success is True
    assert HttpResponse(status=404).is_success is False
    assert HttpResponse(status=200, body=b"hello").text() == "hello"


def test_response_json_decodes_the_body() -> None:
    payload = {"order_id": "abc", "quantity": 5}
    response = HttpResponse(status=200, body=json.dumps(payload).encode("utf-8"))
    decoded = response.json()
    assert isinstance(decoded, Mapping)
    assert decoded == payload


def test_response_json_raises_on_a_non_json_body() -> None:
    response = HttpResponse(status=200, body=b"not json")
    with pytest.raises(json.JSONDecodeError):
        response.json()


def test_client_returns_error_status_as_a_response_not_an_exception() -> None:
    # The ADR-0006 contract: an adapter classifies status; the client never pre-judges it.
    client = FakeHttpClient([HttpResponse(status=401, body=b'{"error":"unauthorized"}')])
    response = client.send(HttpRequest(method=HttpMethod.GET, url="u"))
    assert response.status == 401
    assert response.is_success is False


def test_client_raises_http_error_only_for_a_transport_failure() -> None:
    client = FakeHttpClient([HttpError("connection refused")])
    with pytest.raises(HttpError):
        client.send(HttpRequest(method=HttpMethod.GET, url="u"))


class _CapturingResponse:
    """A minimal stand-in for a urllib response usable as a context manager."""

    status = 200
    headers: Mapping[str, str] = {}

    def read(self) -> bytes:
        return b"{}"

    def __enter__(self) -> _CapturingResponse:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _capture_sent_request(
    monkeypatch: pytest.MonkeyPatch, request: HttpRequest
) -> urllib.request.Request:
    captured: dict[str, urllib.request.Request] = {}

    def fake_urlopen(req: urllib.request.Request, timeout: float) -> _CapturingResponse:
        captured["request"] = req
        return _CapturingResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    UrllibHttpClient().send(request)
    return captured["request"]


def test_urllib_client_sets_a_product_user_agent_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # urllib's stock agent is blocked by Upstox's CDN (Cloudflare 1010); the client must send
    # an explicit product agent so a live call reaches the venue at all (ADR-0006).
    sent = _capture_sent_request(
        monkeypatch, HttpRequest(method=HttpMethod.GET, url="https://example.test/x")
    )
    assert sent.get_header("User-agent") == DEFAULT_USER_AGENT


def test_urllib_client_preserves_a_caller_supplied_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _capture_sent_request(
        monkeypatch,
        HttpRequest(
            method=HttpMethod.GET,
            url="https://example.test/x",
            headers={"User-Agent": "custom/9.9"},
        ),
    )
    assert sent.get_header("User-agent") == "custom/9.9"
