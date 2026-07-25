"""One-command Upstox daily login: browser login in, cached access token out (ADR-0006).

Upstox access tokens last only until the next 03:30 IST cutoff, so a token has to be minted
once per trading day. This script automates every part of that ritual except the browser login
itself (which needs the operator's Upstox username, password, and PIN/TOTP -- Algroww never sees
those). It:

  1. reads the app credentials (api_key / api_secret / redirect_uri) from
     ``.secrets/upstox_credentials.json`` (or the ``UPSTOX_API_KEY`` / ``UPSTOX_API_SECRET`` /
     ``UPSTOX_REDIRECT_URI`` environment variables);
  2. prints the Upstox authorization URL to open in a browser;
  3. waits for the operator to log in and paste back the redirect URL (or the bare code);
  4. exchanges the code for the day's access token against the real token endpoint; and
  5. caches the token, with its computed expiry, to ``.secrets/upstox_token.json`` -- git-ignored
     -- so the verification script and a live session pick it up automatically.

Usage:

    uv run python scripts/upstox_login.py

Nothing secret is passed on the command line or printed; the token is written only to the
git-ignored cache file.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from algroww.execution.upstox_auth import (
    AppCredentials,
    FileTokenStore,
    build_login_url,
    exchange_authorization_code,
    extract_authorization_code,
    read_app_credentials,
)
from algroww.foundation.core.errors import AlgrowwError
from algroww.foundation.net.http import UrllibHttpClient

_SECRETS_DIR = Path(__file__).resolve().parent.parent / ".secrets"
_CREDENTIALS_FILE = _SECRETS_DIR / "upstox_credentials.json"
_TOKEN_FILE = _SECRETS_DIR / "upstox_token.json"


def _fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def _load_credentials() -> AppCredentials:
    """Read app credentials from the environment first, then the git-ignored secrets file."""
    env = {
        "api_key": os.environ.get("UPSTOX_API_KEY", "").strip(),
        "api_secret": os.environ.get("UPSTOX_API_SECRET", "").strip(),
        "redirect_uri": os.environ.get("UPSTOX_REDIRECT_URI", "").strip(),
    }
    if all(env.values()):
        print("Using app credentials from the environment.")
        return read_app_credentials(env)
    if _CREDENTIALS_FILE.exists():
        print(f"Using app credentials from {_CREDENTIALS_FILE}.")
        data: object = json.loads(_CREDENTIALS_FILE.read_text(encoding="utf-8"))
        return read_app_credentials(data)
    _fail(
        f"no app credentials found. Set UPSTOX_API_KEY/UPSTOX_API_SECRET/UPSTOX_REDIRECT_URI, "
        f"or copy .secrets/upstox_credentials.template.json to {_CREDENTIALS_FILE} and fill it in."
    )
    raise AssertionError("unreachable")  # _fail raises; keeps the type checker happy


def main(argv: list[str] | None = None) -> int:
    credentials = _load_credentials()

    login_url = build_login_url(credentials)
    print("\n1. Open this URL in your browser and log in to Upstox:\n")
    print(f"   {login_url}\n")
    print(
        "2. After logging in, your browser is redirected to your redirect URI with a\n"
        "   '?code=...' parameter. Copy the FULL address bar (or just the code) and paste it\n"
        "   below.\n"
    )
    try:
        pasted = input("Paste the redirect URL (or code): ")
    except EOFError:
        _fail("no input received")
        return 1

    code = extract_authorization_code(pasted)
    print("\nExchanging the authorization code for an access token...")
    token = exchange_authorization_code(
        UrllibHttpClient(),
        credentials,
        code,
        obtained_at=datetime.now(tz=UTC),
    )

    FileTokenStore(_TOKEN_FILE).save(token)
    print("  OK: access token obtained and cached.")
    print(f"  Cached to: {_TOKEN_FILE}")
    print(f"  Valid until: {token.expires_at.isoformat()} (03:30 IST cutoff)")
    print(
        "\nYou can now run the verification script; it reads this cached token automatically:\n"
        '   uv run python scripts/verify_upstox.py --symbol INFY \\\n'
        '       --instrument-key "NSE_EQ|INE009A01021" --check-account\n'
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except AlgrowwError as error:
        _fail(str(error))
