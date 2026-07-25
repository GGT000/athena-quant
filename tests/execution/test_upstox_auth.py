"""Tests for the Upstox token-automation layer (ADR-0006).

Every exchange runs through a fake :class:`HttpClient` returning canned token JSON, so the
code->token->cache flow is exercised with zero network. The browser-login step is out of scope
by design (it is a human action); these tests cover everything Algroww automates around it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from algroww.execution.upstox_auth import (
    AppCredentials,
    CachedToken,
    FileTokenStore,
    build_login_url,
    exchange_authorization_code,
    extract_authorization_code,
    load_valid_token,
    next_token_expiry,
    read_app_credentials,
)
from algroww.foundation.core.errors import ConfigurationError
from algroww.foundation.net.http import HttpRequest, HttpResponse

_IST = timezone(timedelta(hours=5, minutes=30))
_CREDS = AppCredentials(
    api_key="key", api_secret="secret", redirect_uri="https://app.example.com/callback"
)


class _FakeHttpClient:
    """Replays one canned response for every request; records requests for assertions."""

    def __init__(self, response: HttpResponse) -> None:
        self._response = response
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return self._response


def _token_response(token: str) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps({"access_token": token}).encode("utf-8"))


# --- build_login_url ------------------------------------------------------
def test_build_login_url_carries_the_client_id_and_redirect() -> None:
    url = build_login_url(_CREDS)
    assert url.startswith("https://api.upstox.com/v2/login/authorization/dialog?")
    assert "response_type=code" in url
    assert "client_id=key" in url
    assert "redirect_uri=https%3A%2F%2Fapp.example.com%2Fcallback" in url


def test_build_login_url_includes_an_optional_state() -> None:
    assert "state=xyz" in build_login_url(_CREDS, state="xyz")


# --- extract_authorization_code -------------------------------------------
def test_extract_code_from_a_full_redirect_url() -> None:
    landed = "https://app.example.com/callback?code=abc123&state=xyz"
    assert extract_authorization_code(landed) == "abc123"


def test_extract_code_accepts_a_bare_code() -> None:
    assert extract_authorization_code("  abc123  ") == "abc123"


def test_extract_code_rejects_a_url_without_a_code() -> None:
    with pytest.raises(ConfigurationError):
        extract_authorization_code("https://app.example.com/callback?state=xyz")


def test_extract_code_rejects_empty_input() -> None:
    with pytest.raises(ConfigurationError):
        extract_authorization_code("   ")


# --- read_app_credentials -------------------------------------------------
def test_read_app_credentials_parses_a_complete_mapping() -> None:
    creds = read_app_credentials(
        {"api_key": "k", "api_secret": "s", "redirect_uri": "https://r"}
    )
    assert creds == AppCredentials(api_key="k", api_secret="s", redirect_uri="https://r")


def test_read_app_credentials_rejects_a_missing_field() -> None:
    with pytest.raises(ConfigurationError):
        read_app_credentials({"api_key": "k", "api_secret": "s"})


def test_read_app_credentials_rejects_a_blank_field() -> None:
    with pytest.raises(ConfigurationError):
        read_app_credentials({"api_key": "k", "api_secret": "  ", "redirect_uri": "https://r"})


# --- next_token_expiry ----------------------------------------------------
def test_expiry_is_the_next_cutoff_for_a_token_minted_during_the_day() -> None:
    obtained = datetime(2026, 7, 25, 9, 0, tzinfo=_IST)  # 09:00 IST -> expires next 03:30 IST
    assert next_token_expiry(obtained) == datetime(2026, 7, 26, 3, 30, tzinfo=_IST)


def test_expiry_rolls_a_day_for_a_token_minted_after_the_cutoff() -> None:
    obtained = datetime(2026, 7, 25, 4, 0, tzinfo=_IST)  # 04:00 IST is already past 03:30
    assert next_token_expiry(obtained) == datetime(2026, 7, 26, 3, 30, tzinfo=_IST)


def test_expiry_normalises_a_utc_instant_into_ist() -> None:
    obtained = datetime(2026, 7, 25, 3, 30, tzinfo=UTC)  # 09:00 IST
    assert next_token_expiry(obtained) == datetime(2026, 7, 26, 3, 30, tzinfo=_IST)


def test_expiry_requires_an_aware_instant() -> None:
    with pytest.raises(ConfigurationError):
        next_token_expiry(datetime(2026, 7, 25, 9, 0))  # naive


# --- exchange_authorization_code ------------------------------------------
def test_exchange_posts_the_code_and_caches_the_token_with_expiry() -> None:
    client = _FakeHttpClient(_token_response("fresh-token"))
    obtained = datetime(2026, 7, 25, 9, 0, tzinfo=_IST)

    token = exchange_authorization_code(client, _CREDS, "auth-code", obtained_at=obtained)

    request = client.requests[0]
    assert request.url.endswith("/login/authorization/token")
    assert request.body is not None
    assert b"grant_type=authorization_code" in request.body
    assert b"code=auth-code" in request.body
    assert token.access_token == "fresh-token"
    assert token.obtained_at == obtained
    assert token.expires_at == datetime(2026, 7, 26, 3, 30, tzinfo=_IST)


# --- CachedToken + FileTokenStore round-trip ------------------------------
def test_cached_token_round_trips_through_the_file_store(tmp_path: Path) -> None:
    store = FileTokenStore(tmp_path / "nested" / "upstox_token.json")
    token = CachedToken(
        access_token="t",
        obtained_at=datetime(2026, 7, 25, 9, 0, tzinfo=_IST),
        expires_at=datetime(2026, 7, 26, 3, 30, tzinfo=_IST),
    )

    store.save(token)  # also creates the parent directory
    assert store.load() == token


def test_file_store_returns_none_when_no_token_has_been_written(tmp_path: Path) -> None:
    assert FileTokenStore(tmp_path / "absent.json").load() is None


def test_file_store_rejects_a_malformed_token_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"access_token": "t"}), encoding="utf-8")  # no timestamps
    with pytest.raises(ConfigurationError):
        FileTokenStore(path).load()


# --- load_valid_token -----------------------------------------------------
def _store_with(token: CachedToken, tmp_path: Path) -> FileTokenStore:
    store = FileTokenStore(tmp_path / "upstox_token.json")
    store.save(token)
    return store


def test_load_valid_token_returns_a_live_token(tmp_path: Path) -> None:
    token = CachedToken(
        access_token="live",
        obtained_at=datetime(2026, 7, 25, 9, 0, tzinfo=_IST),
        expires_at=datetime(2026, 7, 26, 3, 30, tzinfo=_IST),
    )
    store = _store_with(token, tmp_path)
    now = datetime(2026, 7, 25, 15, 0, tzinfo=_IST)
    assert load_valid_token(store, now=now) == "live"


def test_load_valid_token_refuses_an_expired_token(tmp_path: Path) -> None:
    token = CachedToken(
        access_token="stale",
        obtained_at=datetime(2026, 7, 24, 9, 0, tzinfo=_IST),
        expires_at=datetime(2026, 7, 25, 3, 30, tzinfo=_IST),
    )
    store = _store_with(token, tmp_path)
    now = datetime(2026, 7, 25, 9, 0, tzinfo=_IST)  # past expiry
    with pytest.raises(ConfigurationError) as caught:
        load_valid_token(store, now=now)
    assert "expired" in str(caught.value)


def test_load_valid_token_reports_a_missing_token(tmp_path: Path) -> None:
    store = FileTokenStore(tmp_path / "absent.json")
    with pytest.raises(ConfigurationError) as caught:
        load_valid_token(store, now=datetime(2026, 7, 25, 9, 0, tzinfo=_IST))
    assert "upstox_login.py" in str(caught.value)
