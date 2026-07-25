# Runbook — Paper Trading a Strategy on Upstox

This runbook is the operational companion to the Phase 4.5 bindings (ADR-0006). It explains
how to take a strategy that already backtests and run it as a **paper session** against live
Upstox market data, on a live clock, with no real capital at risk. Live trading is the same
procedure with `run_mode = "live"` and a funded account — read the safety notes first.

> **Scope and honesty.** The **market-data read path** (`UpstoxMarketData`: historical daily
> candles) has now been cross-checked against the official Upstox v2 SDK **and live-verified**
> against the venue (`scripts/verify_upstox.py`, stage 1) — see the ADR-0006 addendum. Three
> real bugs were found and fixed in the process (a Cloudflare User-Agent block, a day-interval
> range cap requiring windowed fetches, and `tradingsymbol`/`exchange_timestamp` field
> mismatches). The **order-placement, account, and OAuth token-exchange paths**
> (`UpstoxHttpTransport.place_order` / `poll_fills` / `positions` and the token flow) remain
> **field-checked against the SDK but not yet live-verified** — they require a funded
> credential. Treat the first live *order* run as a verification exercise, not a trusted
> execution, and use `scripts/verify_upstox.py --check-account` (read-only) before
> `--place-test-order`.

---

## 1. What a paper session is

A paper session runs the **identical** protected core a backtest runs — strategy, portfolio
construction, the unbypassable risk gate, the shared execution engine — but wired to:

- a **live clock** (`SystemClock`) with a freshness guard, instead of a simulated clock;
- **live Upstox market data** (`UpstoxMarketData`) serving completed daily bars under the
  same point-in-time contract the backtest uses;
- a **paper broker** (`PaperBroker`) that simulates fills locally against the live feed —
  the shared simulated fill core, pointed at real-time data — so the session commits **no
  real capital** and places **no order on the exchange**, while keeping the identical
  decide-on-close / fill-at-next-open mechanics a backtest uses.

The broker is the one place paper and live genuinely diverge (doc 06 §5.3, ADR-0005): a
**live** run wires `UpstoxBroker`, which places real market orders on the venue; a **paper**
run wires `PaperBroker`, which never touches the exchange. Both satisfy the neutral `Broker`
protocol, so the choice is a pure wiring decision made from `run_mode`.

Mode is a **configuration** value (`run_mode`), realised by wiring at the composition root.
Nothing in the core knows whether it is backtesting, papering, or trading live.

---

## 2. Prerequisites

1. **An Upstox account and a registered API app.** From the Upstox developer console you need
   the app's `api_key`, `api_secret`, and the `redirect_uri` you registered.
2. **The instrument keys for your universe.** Every `Symbol` you trade must map to its Upstox
   instrument key (e.g. `NSE_EQ|INE009A01021` for INFY). You supply this as the
   `instrument_keys` mapping. A future Data Engine slice will resolve these from an instrument
   master; for now they are provided explicitly.
3. **The day's access token.** Upstox v2 uses a daily browser login: you log in, receive a
   short-lived `authorization_code`, and exchange it for an `access_token` valid until the
   next pre-market cutoff (~03:30 IST). Algroww automates all of this except the browser login
   itself (which needs your Upstox username/password/PIN/TOTP and is deliberately never seen or
   stored by Algroww) — see §4.

---

## 3. Configuration

Configuration is TOML (doc 09 §5). A minimal paper config:

```toml
run_mode = "paper"
environment = "paper-desk"

[secret_refs]
broker_credentials = "UPSTOX_ACCESS_TOKEN"
```

Notes:

- `secret_refs.broker_credentials` is a **reference**, not a secret. Its value is the *name of
  the environment variable* that holds the day's access token. No credential is ever written
  to the repository or the config file (doc 09 §5.4).
- A paper/live config must **not** set `simulation_start` (that is a backtest-only field); the
  configuration validator rejects it if present.

---

## 4. Acquiring the day's token (automated login)

Algroww ships a one-command login helper that collapses the daily ritual to a single browser
login. It is the recommended path.

**One-time setup.** Put your app credentials in the git-ignored secrets folder:

```powershell
Copy-Item .secrets/upstox_credentials.template.json .secrets/upstox_credentials.json
# then edit .secrets/upstox_credentials.json and fill in api_key / api_secret / redirect_uri
```

(Or export `UPSTOX_API_KEY` / `UPSTOX_API_SECRET` / `UPSTOX_REDIRECT_URI` instead — the helper
reads the environment first, then the file.)

**Each trading morning.** Run:

```powershell
uv run python scripts/upstox_login.py
```

It prints an Upstox login URL. Open it in a browser, log in (username + password + PIN/TOTP),
and Upstox redirects you to your `redirect_uri` with a `?code=...` parameter. Paste that full
redirect URL (or just the code) back into the prompt. The helper exchanges the code for the
day's access token and caches it — with its expiry — to `.secrets/upstox_token.json` (git
-ignored). The verification script and a live session read that cache automatically; you do not
need to export anything.

Only the browser login is manual; the code exchange, expiry tracking, caching, and later
loading are all automated. The `.secrets/` folder is git-ignored (except its README and
`*.template.json`), so no credential or token ever reaches the repository.

**Manual override.** For a quick test you can still set the token in the environment directly;
it takes precedence over the cache:

```powershell
$env:UPSTOX_ACCESS_TOKEN = "the-days-access-token"
```

The token is read once at startup. If it is missing or expired, the login helper and the
verification/bootstrap paths **fail fast** with a `ConfigurationError` naming the exact command
to run — a missing or stale credential can never lead to a half-started session.

---

## 5. Starting a paper session (programmatically)

There is no config-file schema for the *research wiring* itself — the strategy, portfolio
engine, risk engine, and universe are Python objects assembled in a small startup script. The
bootstrap (`algroww.app.build_upstox_session`) constructs the Upstox edges from the resolved
token, drives them through the validated composition root, and returns a `SessionRunner`.

```python
from decimal import Decimal

from algroww.app import (
    UpstoxAppCredentials,
    UpstoxLiveWiring,
    build_upstox_session,
)
from algroww.domain.portfolio import PortfolioEngine, WeightedConstructor
from algroww.domain.risk import RiskEngine
from algroww.domain.strategy import BuyAndHoldStrategy
from algroww.foundation.config.loader import TomlConfigLoader
from algroww.foundation.core.identifiers import Symbol

INFY = Symbol("INFY")

wiring = UpstoxLiveWiring(
    instrument_keys={INFY: "NSE_EQ|INE009A01021"},
    app_credentials=UpstoxAppCredentials(
        api_key="your-api-key",
        api_secret="your-api-secret",
        redirect_uri="https://your.app/callback",
    ),
    portfolio=PortfolioEngine(capital=Decimal(200_000), constructor=WeightedConstructor()),
    risk=RiskEngine(),
    universe=[INFY],
    strategy=BuyAndHoldStrategy(symbol=INFY),
)

session = build_upstox_session(
    loader=TomlConfigLoader("config/paper.toml"),
    wiring=wiring,
)

# Blocks, ticking once per trading day just after the NSE close, until stopped.
outcome = session.runner.run()
print(f"session ended: ticks={outcome.ticks} halted={outcome.halted} {outcome.halt_reason}")
```

Multi-strategy is a pure wiring change: pass `strategies={StrategyId("a"): ...}` and a
`MultiStrategyPortfolioEngine` (with a `CapitalAllocation`) instead of the single `strategy`
and `PortfolioEngine`. Nothing else changes.

### 5a. Quick start — the ready-made runner

For a bounded, on-demand run there is a ready-made script that wires exactly the example above
(buy-and-hold INFY, sized against a configurable capital) and reads the day's token straight
from the login cache:

```bash
uv run python scripts/upstox_login.py       # once per day — obtain the token
uv run python scripts/paper_trade.py         # run one tick now, print the outcome
uv run python scripts/paper_trade.py --capital 250000 --ticks 1
```

Unlike the daily-after-close cadence in the snippet above, this runner ticks **immediately** a
bounded number of times (`--ticks`, default 1) so it can be exercised on demand rather than
waiting for the next NSE close. It commits no real capital and places nothing on the exchange.

A run after the close routes an order that stays **pending** — the tick report shows the order
was *submitted* to the paper broker, not that it filled. That is correct: a daily strategy
decides on the last completed bar and fills at the **next** session's open (decide-on-close /
fill-at-next-open, no lookahead), so a fill only appears once a fresh session bar exists. This
is the same mechanic a backtest uses; it is not a failure.

---

## 6. Cadence — when ticks happen

The default schedule is `DailyAfterCloseSchedule`: the session acts **once per trading day,
just after the NSE 15:30 IST close**, when that day's daily bar is final and visible under the
point-in-time contract. This matches the v1 daily-rebalance model.

- Weekends are skipped automatically.
- **Holidays are not yet modelled.** The NSE trading-holiday calendar is a deferred extension
  (doc 06 §11). On a holiday the schedule may still propose a tick; the tick then fails safe
  (no fresh bar → no target → no order), so the effect is a missed cadence, never a wrong
  trade. Wire a holiday calendar behind the `SessionSchedule` port when it lands.
- To bound a run (e.g. for a controlled trial), pass
  `schedule=DailyAfterCloseSchedule(max_sessions=N)` or `end_date=...` to
  `build_upstox_session`.

---

## 7. What happens each tick

1. **Pre-flight (once, before the first tick).** The runtime asserts the clock is fresh and
   probes the broker with a `positions()` read. A stale or absent token surfaces here as a
   `BrokerAuthError` and the session **halts before trading**.
2. **Observe.** Completed daily bars for the universe are fetched from Upstox and filtered
   point-in-time — an in-progress or future session can never leak into the decision.
3. **Decide.** The strategy produces intent; the portfolio engine proposes a target book.
4. **Risk gate.** The target is validated. A rejection is **normal** — it is recorded and the
   session continues; no orders are placed.
5. **Route.** The execution engine reconciles the intended book against broker-reported truth,
   diffs the approved target against actual holdings, and places market orders to close the
   gap. A tripped kill-switch or a broker failure **halts** placement fail-safe (no blind
   retry, ADR-0005).

---

## 8. Fail-safe behaviour — how a session stops

The `SessionRunner` supervises the loop and stops on any of:

- **A raised error** from pre-flight or a tick (`ClockError`, `BrokerError`, `DataError`).
  The session halts, an alert is sent (if a channel is wired), and the outcome records the
  reason. **No retry** is attempted.
- **A halted tick report** — a tripped kill-switch or a broker failure surfaced by the
  execution engine without raising. Treated identically: stop and alert.
- **Schedule end** — a bounded schedule returning no further instant. This is a clean
  completion (`halted = False`), not a fail-safe stop.

A risk rejection is *not* a halt; the session ticks through it.

---

## 9. Going live

To trade real capital, change `run_mode` to `"live"` and use a funded account's token. The
assembly, cadence, risk gate, and fail-safe behaviour are **identical**; paper and live differ
only in the config value and, as a consequence of it, the broker behind the execution engine —
`PaperBroker` (simulated fills, no venue order) in paper, `UpstoxBroker` (real market orders)
in live. Before the first live session:

0. **Register a static IP with Upstox (HARD PREREQUISITE for order placement).** Upstox blocks
   its **order-related** APIs (place/modify/cancel order) unless the request originates from a
   static IP address pre-registered against your API app. Read-only APIs (market-data candles,
   positions) are **not** subject to this, which is why data and account checks succeed while an
   order attempt fails. An unregistered caller gets:

   ```
   HTTP 403: UDAPI1154: Access to this API is blocked due to static IP restrictions.
   Reason: No static IP has been configured.
   ```

   This was confirmed live on 2026-07-25: stages 1–2 of `scripts/verify_upstox.py` (data +
   account) passed and the order POST was **authenticated and reached the endpoint** — the only
   block was the static-IP policy, so the wire format itself is validated up to that gate. To
   clear it: obtain a static IP (a fixed ISP IP, or run Algroww from a cloud VM / VPN egress with
   a stable public IP), then register that IP in the Upstox developer console under your app's
   settings. Order placement only works from a machine whose public IP matches a registered one.

1. **Verify the remaining Upstox wire.** With the static IP cleared, place ONE real (or AMO)
   order via `scripts/verify_upstox.py --place-test-order` and reconcile the resulting
   order/fill against the Upstox web terminal — the order-placement and trade-poll response
   shapes are the last part of the wire not yet exercised end-to-end against the live venue.
2. **Start tiny.** Deploy a small amount of capital first (doc 08 research lifecycle:
   small-capital deployment precedes production).
3. **Wire an alert channel and a kill switch.** Pass `alert_channel=` and `kill_switch=` to
   `build_upstox_session` so a halt reaches you and you can trip the switch out-of-band.

---

## 10. Known deferrals (tracked, by design)

- **Order placement requires a registered static IP** (Upstox `UDAPI1154`); until one is
  configured, only the read-only (market-data, positions) paths are usable. Verified live
  2026-07-25 — see §9 step 0.
- Concrete Upstox market-data and account shapes are **live-verified** (2026-07-25); the
  order-placement / trade-poll response shapes remain unverified pending the static-IP gate.
- Intraday / WebSocket streaming market data is deferred; v1 serves completed **daily** bars.
- The NSE trading-**holiday calendar** is deferred; the weekend roll is naive.
- Symbol → instrument-key resolution is supplied explicitly; an **instrument master** in the
  Data Engine will replace the hand-supplied mapping.
- The authorization-code **token exchange** exists at the transport layer but the v1 bootstrap
  uses a pre-obtained token; an automated-login bootstrap is a later phase.
