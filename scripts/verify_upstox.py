"""Staged, safe verification of the live Upstox v2 wire binding (ADR-0006).

The Upstox transport (``algroww.execution.upstox_transport``) and market-data feed
(``algroww.data.upstox_data``) are unit-tested behind a fake HTTP client with canned JSON.
Their endpoint paths, request bodies, and response shapes have been cross-checked against the
official Upstox Python SDK models, but a real round-trip against the live venue can only be
done with a genuine access token. This script *is* that round-trip, staged from zero-risk to
capital-touching so the first live contact is a controlled verification exercise, never a
trusted execution.

It wires the **real** ``UrllibHttpClient`` under the **real** adapters, so every byte it sends
is exactly what a paper/live session would send. It contains no trading logic.

Stages (each opt-in beyond the first):

  1. market-data (default, ZERO RISK, read-only): fetch daily candles for one instrument and
     print the most recent bars. Upstox's historical-candle endpoint needs no authorization,
     so this verifies the data path and instrument-key mapping on its own.
  2. --check-account (READ-ONLY, needs a valid token): fetch the account's open positions.
     Confirms the OAuth bearer token and the order/portfolio response shapes without placing
     anything.
  3. --place-test-order SYMBOL QTY (PLACES A REAL ORDER, needs a funded account and both
     --i-understand-this-places-a-real-order and a token): submit one market order and poll
     the day's trades back. This is the only stage that commits capital; it is guarded so it
     can never fire by accident. Add --amo to place it as an after-market order (queued for the
     next session's open) so the order path can be exercised while the market is closed.

The access token is read from the environment (``UPSTOX_ACCESS_TOKEN``), never a command-line
argument, so it does not leak into shell history or process listings. Instrument keys are not
secret and are passed on the command line.

Example:

    $env:UPSTOX_ACCESS_TOKEN = "<the day's token>"
    uv run python scripts/verify_upstox.py --symbol INFY --instrument-key "NSE_EQ|INE009A01021"
    uv run python scripts/verify_upstox.py --symbol INFY \
        --instrument-key "NSE_EQ|INE009A01021" --check-account
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from algroww.data.upstox_data import UpstoxMarketData
from algroww.execution.broker import Order
from algroww.execution.primitives import OrderSide
from algroww.execution.upstox_auth import FileTokenStore, load_valid_token
from algroww.execution.upstox_transport import UpstoxCredentials, UpstoxHttpTransport
from algroww.foundation.core.errors import AlgrowwError
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.net.http import UrllibHttpClient

_TOKEN_ENV = "UPSTOX_ACCESS_TOKEN"
_TOKEN_FILE = Path(__file__).resolve().parent.parent / ".secrets" / "upstox_token.json"


def _read_token() -> str:
    """Resolve the day's token: the cached login file first, then the env var override.

    The cached file is what ``scripts/upstox_login.py`` writes, so the common path needs no
    environment setup. ``UPSTOX_ACCESS_TOKEN`` still works as an explicit override for a quick
    manual test. Returns an empty string when neither is present (the caller decides if that is
    fatal -- market data needs no token, the account/order stages do).
    """
    env_token = os.environ.get(_TOKEN_ENV, "").strip()
    if env_token:
        return env_token
    try:
        return load_valid_token(FileTokenStore(_TOKEN_FILE), now=datetime.now(tz=UTC))
    except AlgrowwError:
        return ""


def _require_token() -> str:
    token = _read_token()
    if not token:
        _fail(
            f"no valid access token: run 'uv run python scripts/upstox_login.py' to obtain one, "
            f"or set {_TOKEN_ENV} to the day's Upstox token (see docs/RUNBOOK_PAPER_TRADING.md "
            "section 2)."
        )
    return token


def _fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(2)


def verify_market_data(
    symbol: Symbol, instrument_key: str, base_url: str, bars: int, history_days: int
) -> None:
    print(f"[1/*] market-data: fetching daily candles for {symbol.value} ({instrument_key})")
    token = _read_token()
    feed = UpstoxMarketData(
        UrllibHttpClient(),
        {symbol: instrument_key},
        # Historical candles need no authorization; an absent token is fine for this stage.
        access_token=token or "unauthenticated",
        base_url=base_url,
        history_start=date.today() - timedelta(days=history_days),
    )
    history = feed.history_as_of(symbol, datetime.now(tz=UTC))
    if not history:
        _fail(
            "no candles returned. Check the instrument key (exchange|ISIN form) and that the "
            "venue has history for it. If the request itself failed, the error is above."
        )
    print(f"  OK: {len(history)} bars knowable now; most recent {min(bars, len(history))}:")
    for bar in history[-bars:]:
        print(
            f"    {bar.session.isoformat()}  "
            f"O={bar.open} H={bar.high} L={bar.low} C={bar.close} V={bar.volume}"
        )


def _transport(instrument_key: str, symbol: Symbol, base_url: str) -> UpstoxHttpTransport:
    token = _require_token()
    credentials = UpstoxCredentials(
        api_key="",
        api_secret="",
        redirect_uri="",
        access_token=token,
    )
    transport = UpstoxHttpTransport(
        UrllibHttpClient(),
        credentials,
        {symbol: instrument_key},
        base_url=base_url,
    )
    transport.refresh_token()
    return transport


def verify_account(symbol: Symbol, instrument_key: str, base_url: str) -> None:
    print("[2/*] account: fetching open positions (read-only)")
    transport = _transport(instrument_key, symbol, base_url)
    positions = transport.positions()
    if not positions:
        print("  OK: token accepted; the account currently holds no open positions.")
        return
    print(f"  OK: token accepted; {len(positions)} open position(s):")
    for held, quantity in positions.items():
        print(f"    {held.value}: {quantity}")


def place_test_order(
    symbol: Symbol,
    instrument_key: str,
    base_url: str,
    side: OrderSide,
    quantity: int,
    is_amo: bool,
) -> None:
    order_kind = "after-market (AMO)" if is_amo else "market"
    print(
        f"[3/*] order: placing a REAL {side.name} {order_kind} order for {quantity} "
        f"{symbol.value} -- this commits capital"
    )
    transport = _transport(instrument_key, symbol, base_url)
    order = Order(symbol=symbol, side=side, quantity=quantity)
    now = datetime.now(tz=UTC)
    order_id = transport.place_order(order, now, is_amo=is_amo)
    print(f"  OK: venue accepted the order; order_id={order_id}")
    if is_amo:
        print(
            "  NOTE: this is an after-market order. The venue queues it and submits it at the "
            "next session's open; it will show in the Upstox order book as a pending AMO now "
            "and fill after the market opens. No fill is expected until then."
        )
    fills = transport.poll_fills(now)
    matched = [venue_fill for venue_fill in fills if venue_fill.order_id == order_id]
    if not matched:
        print("  NOTE: no fill for this order yet (it may still be pending). Re-check later.")
        return
    for venue_fill in matched:
        fill = venue_fill.fill
        print(
            f"  FILL: {fill.side.name} {fill.quantity} {fill.symbol.value} "
            f"@ {fill.price} at {fill.fill_time.isoformat()}"
        )


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Staged verification of the live Upstox v2 binding (ADR-0006).",
    )
    parser.add_argument("--symbol", required=True, help="Algroww symbol, e.g. INFY")
    parser.add_argument(
        "--instrument-key",
        required=True,
        help='Upstox instrument key, e.g. "NSE_EQ|INE009A01021"',
    )
    parser.add_argument(
        "--base-url",
        default="https://api.upstox.com/v2",
        help="Upstox API base (override for a sandbox host)",
    )
    parser.add_argument("--bars", type=int, default=5, help="how many recent bars to print")
    parser.add_argument(
        "--history-days",
        type=int,
        default=365,
        help="how far back to fetch daily bars (bounded to limit venue round-trips)",
    )
    parser.add_argument(
        "--check-account",
        action="store_true",
        help="stage 2: fetch open positions (read-only, needs a valid token)",
    )
    parser.add_argument(
        "--place-test-order",
        action="store_true",
        help="stage 3: place ONE real market order (needs the acknowledgement flag)",
    )
    parser.add_argument(
        "--side",
        choices=("buy", "sell"),
        default="buy",
        help="side for the test order",
    )
    parser.add_argument(
        "--quantity", type=int, default=1, help="quantity for the test order"
    )
    parser.add_argument(
        "--amo",
        action="store_true",
        help="place stage 3 as an after-market order (queued for the next session's open); "
        "use this to test the order path while the market is closed",
    )
    parser.add_argument(
        "--i-understand-this-places-a-real-order",
        action="store_true",
        help="required acknowledgement to arm stage 3",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)
    symbol = Symbol(value=args.symbol)
    try:
        verify_market_data(
            symbol, args.instrument_key, args.base_url, args.bars, args.history_days
        )
        if args.check_account or args.place_test_order:
            verify_account(symbol, args.instrument_key, args.base_url)
        if args.place_test_order:
            if not args.i_understand_this_places_a_real_order:
                _fail(
                    "--place-test-order needs --i-understand-this-places-a-real-order. "
                    "This stage submits a REAL order and commits capital."
                )
            side = OrderSide.BUY if args.side == "buy" else OrderSide.SELL
            place_test_order(
                symbol, args.instrument_key, args.base_url, side, args.quantity, args.amo
            )
    except AlgrowwError as exc:
        _fail(f"venue call failed ({type(exc).__name__}): {exc}")
    print("DONE: all requested stages passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
