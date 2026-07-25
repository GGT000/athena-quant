"""Automating the Upstox daily-token ritual around the manual browser login (ADR-0006).

Upstox v2 authentication is a two-step OAuth flow:

1. **Browser login** -- the operator opens an Upstox authorization URL and enters their Upstox
   username, password, and PIN/TOTP. Upstox redirects back with a short-lived
   ``authorization_code``. This step *must* be done by a human at a browser; it is the 2FA gate
   on the account, and Algroww deliberately never sees or stores those login secrets.
2. **Code -> token exchange** -- the app swaps that ``authorization_code`` plus
   ``api_key``/``api_secret``/``redirect_uri`` for the day's ``access_token``. This is already
   implemented by :meth:`UpstoxHttpTransport.refresh_token`.

Everything *around* those two steps is automated here so the daily ritual collapses to one
browser login:

- :func:`build_login_url` constructs the authorization-dialog URL to open in a browser;
- :func:`extract_authorization_code` pulls the ``code`` back out of the pasted redirect URL;
- :func:`exchange_authorization_code` performs the code->token exchange via the transport;
- :class:`FileTokenStore` caches the resulting token (with its expiry) to a local, git-ignored
  file, and :func:`load_valid_token` reads it back, refusing a stale token loudly rather than
  letting a session start on an expired credential.

Upstox access tokens are valid until a fixed daily cutoff (03:30 IST the next morning), not for
a rolling duration -- the token response carries no ``expires_in`` -- so the expiry is computed
as the next cutoff strictly after the token was obtained (:func:`next_token_expiry`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qs, urlencode, urlparse

from algroww.execution.upstox_transport import (
    DEFAULT_BASE_URL,
    UpstoxCredentials,
    UpstoxHttpTransport,
)
from algroww.foundation.core.errors import ConfigurationError
from algroww.foundation.net.http import HttpClient

#: The Upstox v2 authorization-dialog path appended to the base URL to start a browser login.
_AUTHORIZATION_DIALOG_PATH = "/login/authorization/dialog"

#: Upstox invalidates every access token at this IST wall-clock time each morning, regardless of
#: when it was issued. Expiry is therefore a fixed daily cutoff, not a rolling TTL.
_TOKEN_CUTOFF_HOUR = 3
_TOKEN_CUTOFF_MINUTE = 30

#: India Standard Time; token expiry is reasoned about in the venue's own wall clock.
_IST = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True, slots=True)
class AppCredentials:
    """The non-token half of an Upstox app registration: the client id/secret and redirect.

    These are the durable credentials the operator holds for the whole life of the app (unlike
    the daily access token). They are read from a local, git-ignored file only when a login is
    performed; they are never committed and never needed by a running session (which uses the
    cached token).
    """

    api_key: str
    api_secret: str
    redirect_uri: str


@dataclass(frozen=True, slots=True)
class CachedToken:
    """A day's access token together with the moment it was obtained and when it expires.

    Persisted between the login CLI and a later session so the token survives across processes.
    Expiry is stored explicitly (rather than recomputed on read) so a token minted just before a
    daily cutoff is not mistaken for a fresh one.
    """

    access_token: str
    obtained_at: datetime
    expires_at: datetime

    def is_valid_at(self, moment: datetime) -> bool:
        """Whether the token is still usable at ``moment`` (strictly before its expiry)."""
        _require_aware(moment, "moment")
        return moment < self.expires_at

    def to_json(self) -> str:
        """Serialise to the on-disk JSON shape (ISO-8601 timestamps)."""
        return json.dumps(
            {
                "access_token": self.access_token,
                "obtained_at": self.obtained_at.isoformat(),
                "expires_at": self.expires_at.isoformat(),
            },
            indent=2,
        )

    @classmethod
    def from_mapping(cls, data: object) -> CachedToken:
        """Parse a cached-token mapping, failing loudly on a malformed or partial file."""
        if not isinstance(data, dict):
            raise ConfigurationError("cached token file is not a JSON object")
        token = data.get("access_token")
        obtained = data.get("obtained_at")
        expires = data.get("expires_at")
        if not isinstance(token, str) or not token.strip():
            raise ConfigurationError("cached token file has no 'access_token'")
        if not isinstance(obtained, str) or not isinstance(expires, str):
            raise ConfigurationError("cached token file is missing an ISO-8601 timestamp")
        try:
            obtained_at = datetime.fromisoformat(obtained)
            expires_at = datetime.fromisoformat(expires)
        except ValueError as error:
            raise ConfigurationError(
                f"cached token file has a malformed timestamp: {error}"
            ) from error
        _require_aware(obtained_at, "obtained_at")
        _require_aware(expires_at, "expires_at")
        return cls(access_token=token, obtained_at=obtained_at, expires_at=expires_at)


class TokenStore(Protocol):
    """Persists and retrieves the cached daily token across processes."""

    def load(self) -> CachedToken | None: ...

    def save(self, token: CachedToken) -> None: ...


class FileTokenStore:
    """A :class:`TokenStore` backed by a single local JSON file (git-ignored).

    The file lives outside version control (``.secrets/`` is ``.gitignore``d), so the plaintext
    token never reaches the repository. A missing file is not an error -- it simply means no
    login has happened yet, reported as ``None`` so the caller can prompt for one.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> CachedToken | None:
        if not self._path.exists():
            return None
        try:
            data: object = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ConfigurationError(
                f"could not read cached token {self._path}: {error}"
            ) from error
        return CachedToken.from_mapping(data)

    def save(self, token: CachedToken) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(token.to_json(), encoding="utf-8")


def read_app_credentials(data: object) -> AppCredentials:
    """Parse an app-credentials mapping (``api_key``/``api_secret``/``redirect_uri``).

    Kept separate from file reading so it is testable without disk, and reused by the login CLI.
    Every field is required; a blank or missing one is a fail-fast configuration error rather
    than a half-formed credential that would silently 401 at the token endpoint.
    """
    if not isinstance(data, dict):
        raise ConfigurationError("app credentials must be a JSON object")
    fields = {}
    for name in ("api_key", "api_secret", "redirect_uri"):
        value = data.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ConfigurationError(f"app credentials are missing '{name}'")
        fields[name] = value.strip()
    return AppCredentials(
        api_key=fields["api_key"],
        api_secret=fields["api_secret"],
        redirect_uri=fields["redirect_uri"],
    )


def build_login_url(
    credentials: AppCredentials, *, base_url: str = DEFAULT_BASE_URL, state: str | None = None
) -> str:
    """Construct the Upstox authorization-dialog URL to open in a browser.

    The operator opens this URL, logs in with their Upstox credentials, and is redirected to the
    app's ``redirect_uri`` with a ``code`` query parameter -- the short-lived authorization code.
    ``state`` is an optional opaque round-trip value the caller can use to defeat CSRF.
    """
    query = {
        "response_type": "code",
        "client_id": credentials.api_key,
        "redirect_uri": credentials.redirect_uri,
    }
    if state is not None:
        query["state"] = state
    return f"{base_url.rstrip('/')}{_AUTHORIZATION_DIALOG_PATH}?{urlencode(query)}"


def extract_authorization_code(redirect: str) -> str:
    """Pull the ``code`` out of the redirect URL the browser landed on.

    Accepts either the full redirect URL (``https://.../callback?code=abc&state=...``) or a bare
    code pasted on its own, so the operator can copy whichever is convenient. A URL with no
    ``code`` parameter is a fail-fast error rather than a silent empty code.
    """
    text = redirect.strip()
    if not text:
        raise ConfigurationError("no redirect URL or authorization code was provided")
    parsed = urlparse(text)
    if parsed.query:
        codes = parse_qs(parsed.query).get("code")
        if codes and codes[0].strip():
            return codes[0].strip()
    # A bare code: no URL scheme and no query string was pasted.
    if not parsed.scheme and "=" not in text and "?" not in text:
        return text
    raise ConfigurationError("could not find a 'code' parameter in the pasted redirect")


def next_token_expiry(obtained_at: datetime) -> datetime:
    """The next daily cutoff (03:30 IST) strictly after ``obtained_at``.

    A token obtained before today's cutoff expires today; one obtained after it expires tomorrow.
    Computed in IST because the venue's cutoff is a wall-clock time in that zone.
    """
    _require_aware(obtained_at, "obtained_at")
    ist = obtained_at.astimezone(_IST)
    cutoff = ist.replace(
        hour=_TOKEN_CUTOFF_HOUR, minute=_TOKEN_CUTOFF_MINUTE, second=0, microsecond=0
    )
    if ist >= cutoff:
        cutoff = cutoff + timedelta(days=1)
    return cutoff


def exchange_authorization_code(
    http_client: HttpClient,
    credentials: AppCredentials,
    authorization_code: str,
    *,
    obtained_at: datetime,
    base_url: str = DEFAULT_BASE_URL,
) -> CachedToken:
    """Exchange an authorization code for a cached access token via the real token endpoint.

    Delegates the actual HTTP exchange to :meth:`UpstoxHttpTransport.refresh_token` (the single
    source of truth for the token endpoint's request/response shape), then wraps the resulting
    token with its computed expiry. ``obtained_at`` must be timezone-aware; it anchors the expiry.
    """
    _require_aware(obtained_at, "obtained_at")
    exchange_credentials = UpstoxCredentials(
        api_key=credentials.api_key,
        api_secret=credentials.api_secret,
        redirect_uri=credentials.redirect_uri,
        authorization_code=authorization_code,
    )
    transport = UpstoxHttpTransport(http_client, exchange_credentials, {}, base_url=base_url)
    transport.refresh_token()
    token = transport.access_token
    if token is None:
        raise ConfigurationError("token exchange returned no access token")
    return CachedToken(
        access_token=token,
        obtained_at=obtained_at,
        expires_at=next_token_expiry(obtained_at),
    )


def load_valid_token(store: TokenStore, *, now: datetime) -> str:
    """Return a cached, non-expired access token, or fail loudly telling the operator to log in.

    A missing token and an expired token are distinct, actionable configuration errors -- both
    name the exact command to run -- so a session never starts on an absent or stale credential.
    """
    _require_aware(now, "now")
    cached = store.load()
    if cached is None:
        raise ConfigurationError(
            "no cached Upstox token; run 'uv run python scripts/upstox_login.py' to obtain one"
        )
    if not cached.is_valid_at(now):
        raise ConfigurationError(
            f"cached Upstox token expired at {cached.expires_at.isoformat()}; "
            "run 'uv run python scripts/upstox_login.py' to refresh it"
        )
    return cached.access_token


def _require_aware(moment: datetime, argument: str) -> None:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ConfigurationError(f"{argument} must be timezone-aware")
