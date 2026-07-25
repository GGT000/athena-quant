# Local secrets (never committed)

This folder holds your Upstox credentials and the cached daily access token. The whole
folder is git-ignored (see `.gitignore`) **except** this README and the `*.template.json`
files. Never commit real credentials.

## Files

- `upstox_credentials.json` — your app's `api_key`, `api_secret`, `redirect_uri`. Copy the
  template below and fill it in. Used only by `scripts/upstox_login.py` to exchange a login
  for the day's token.
- `upstox_token.json` — the cached daily access token plus its expiry. Written automatically
  by `scripts/upstox_login.py`; read automatically by the verification script and by a live
  session. You do not edit this by hand (though you may paste a token in for a quick test —
  see below).

## Getting a token (the once-a-day ritual)

```powershell
# One command: prints the login URL, you log in in your browser, paste the redirect back.
uv run python scripts/upstox_login.py
```

The Upstox browser login (your username + password + PIN/TOTP) is the one step that must be
done by a human — Algroww never sees or stores those. Everything after the login (exchanging
the code, caching the token, tracking its expiry) is automated.

## Quick manual token drop (optional, for a fast read-only test)

If you already have today's token and just want the read-only account check to run, create
`upstox_token.json` from `upstox_token.template.json` and paste the token in. The verify
script will pick it up.
