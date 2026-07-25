# ADR-0006: Phase 4.5 operational binding (transport, live data feed, run loop)

- **Status:** Accepted
- **Date:** 2026-07-19
- **Deciders:** Project owner
- **Related:** `06_EXECUTION_AND_BROKER_ARCHITECTURE.md` §5.2 (Upstox adapter, OAuth, error translation); `02_DATA_ARCHITECTURE.md` §2, §5.1–§5.2 (live data provider = Upstox behind the point-in-time contract); `01_SYSTEM_ARCHITECTURE.md` §4.13 (Live Runtime is tick-driven; scheduling is a wiring concern above it); `09_OPERATIONS_ARCHITECTURE.md` §4.3 (clock-sync freshness), §5.4 (secret references); ADR-0001 (contract-before-adapter); ADR-0005 (Phase 4 execution build decisions)

## Context

Phase 4 delivered the *architecture* for paper and live execution: the shared
`ExecutionEngine`, the `PaperBroker`, the `LiveRuntime`/`MultiStrategyLiveRuntime`
wall-clock drivers, and the `UpstoxBroker` **scaffold** over an injected
`UpstoxTransport` port. All of it is contract-complete and green. But three
operational bindings — the pieces that make the difference between "the
architecture supports paper trading" and "a paper session can actually run" — were
deliberately deferred:

1. **A concrete broker transport.** `UpstoxBroker` holds broker logic (lifecycle
   bookkeeping, fill de-duplication, neutral error translation) but the
   `UpstoxTransport` it drives has no concrete implementation — no real HTTP, no
   OAuth token exchange, no JSON mapping.
2. **A live market-data feed.** Only `InMemoryMarketData` (a fixture-backed
   `MarketDataPort`) exists. A live/paper session needs a real-time-sourced provider
   behind the *same* point-in-time contract (doc 02 §2 names Upstox as the live data
   source).
3. **A run loop.** `LiveRuntime.tick()` is deliberately *one* rebalance step, not an
   event loop (doc 01 §4.13: "the scheduling policy is a wiring concern above this
   class"). Nothing yet owns the cadence — preflight-once, then tick on a schedule,
   with fail-safe halt and graceful shutdown.

Two facts shape *how* these can honestly be built:

- **No credentials or network are available at build time.** The exact Upstox v2
  REST/WebSocket endpoints, JSON field names, and OAuth flow cannot be exercised or
  verified against the real venue here. Committing untestable, credentialled network
  code would be the opposite of the platform's testability discipline.
- **The `MarketDataPort` is a daily-bar, point-in-time *pull* contract**
  (`bar_as_of`, `history_as_of`, `first_open_after`), not a streaming push. A live
  data adapter must satisfy *this* shape, which raises the question of how a
  real-time source maps onto a point-in-time daily contract.

## Decision

We resolve the following for Phase 4.5. None alters a doc-02/06 contract or a Phase-4
invariant; they are the concrete operational realisation of the deferred bindings.

- **All venue I/O passes through an injectable HTTP-client seam in the foundation.**
  A single `HttpClient` port (`send(HttpRequest) -> HttpResponse`) plus value types
  and a transport-level `HttpError` live in `algroww.foundation.net`, a peer of the
  existing infra adapters (`EnvSecretResolver`, `SystemClock`). The concrete
  implementation, `UrllibHttpClient`, uses the **standard library** (`urllib.request`)
  so the project keeps `dependencies = []` (ADR-0002 discipline). The client returns
  an `HttpResponse` for *any* HTTP status — it never raises on 4xx/5xx — so
  classification of a venue failure is the *adapter's* single responsibility, not the
  transport's. Both the broker transport and the data feed depend on this one seam, so
  all mapping/OAuth/classification logic is unit-tested with a fake client and **zero
  network**.

- **The concrete Upstox transport is a pure implementation of `UpstoxTransport`,
  isolated behind the seam, and explicitly unverified against the live API.** It maps
  Upstox v2 request/response JSON to the neutral `Order`/`VenueFill`/position shapes
  and maps HTTP status + Upstox error payloads onto the neutral `TransportFailure`
  taxonomy (401/403 → `AUTH`; connection/timeout/5xx → `UNAVAILABLE`; 400/order-reject
  → `REJECTED`; anything unclassifiable → unclassified `TransportError`). The exact
  endpoint paths and field names are documented as **"verify against live Upstox API
  v2 before real-money use"**: they are the one place a real credential/sandbox is
  required, and they are confined so a correction there touches nothing above the
  transport. This is the same honesty posture as the Slice-G scaffold, now with the
  wire threaded behind a testable client.

- **The live data feed serves completed *daily* bars, point-in-time, over REST.**
  `UpstoxMarketData` implements `MarketDataPort` by fetching daily candles through the
  HTTP seam and returning only bars whose `knowledge_time` (session close) is `<= as_of`
  — it never leaks an in-progress or future session, so the anti-lookahead guarantee
  the backtest relies on holds identically live. `first_open_after` serves the next
  session's opening print for the fill-at-next-open convention. **Intraday/WebSocket
  streaming is explicitly deferred** (doc 02 §2 mentions the Upstox WebSocket for a
  later intraday phase): a daily-bar REST feed is sufficient for a daily-rebalance
  paper strategy, and it satisfies the existing contract without reshaping it. This is
  how the daily-contract-vs-real-time-source tension is resolved for v1 — narrow the
  *implementation*, never the contract (doc 02 §3).

- **The run loop is a `SessionRunner` that owns cadence strictly above the tick.**
  It calls `preflight()` once, then drives `tick()` on a cadence supplied by a
  `SessionSchedule` port, sleeping between ticks through an injected `Sleeper` port so
  **tests never touch the wall clock**. It halts fail-safe on a `ClockError` or
  `BrokerError` and on a `TickReport` that reports a kill-switch/broker halt — alerting
  and stopping, never retrying into an uncontrolled state (ADR-0005 fail-safe posture).
  A concrete `DailyAfterCloseSchedule` ticks once per session at/after the NSE close
  (15:30 IST); a full holiday/trading-calendar is deferred (doc 02 defers the calendar
  component) and documented as such. The runner drives any object satisfying a minimal
  `LiveSession` shape (`preflight()` + `tick() -> TickReport`), so it is agnostic to
  single- vs multi-strategy.

- **`algroww.app` is a new outermost orchestration ring.** The `SessionRunner` and the
  paper-session bootstrap live here. Like the composition root, `algroww.app` is an
  assembly layer with the privilege to import `domain`, `data`, `execution`, and
  `foundation`; nothing inner imports it. The bootstrap assembles the Upstox edges from
  resolved secrets, hands them to the existing `CompositionRoot` (unchanged — edges are
  still injected, so the root stays broker-agnostic), and wraps the resulting live
  driver in a `SessionRunner`.

## Alternatives considered

- **Commit a real, credentialled HTTP/WebSocket transport now.** Rejected: it cannot
  be tested or even compiled against the real venue here, so it would ship as
  unverified network code masquerading as complete. Building behind the seam gives a
  fully-tested transport whose only unverified surface is the isolated,
  clearly-flagged endpoint/field mapping.
- **Add an `httpx`/`requests` dependency for the HTTP client.** Rejected: the project
  deliberately has zero runtime dependencies (ADR-0002); `urllib` covers the simple
  request/response need, and the port means a heavier client can be swapped in later
  without touching a caller.
- **Reshape `MarketDataPort` into a streaming/push contract for live.** Rejected: it
  would fork the data contract by mode and break research/production parity (doc 01
  §10) — the whole point is that the *same* point-in-time port serves both. A daily
  REST feed satisfies the existing shape; streaming is a later additive concern.
- **Put the event loop inside `LiveRuntime`.** Rejected: doc 01 §4.13 fixes the tick
  as the unit and the schedule as a concern above it, which is what keeps the runtime
  deterministic and unit-testable without wall-clock sleeping. The `SessionRunner`
  owns cadence; the runtime owns one step.
- **Let the composition root construct the Upstox edges from config.** Rejected: it
  would couple the broker-agnostic root to a specific vendor. The `algroww.app`
  bootstrap constructs the concrete edges and injects them, preserving the root's
  neutrality (the edges remain injected ports, exactly as today).

## Consequences

- **Easier:** a paper session becomes a wiring/config decision — the bootstrap builds
  live edges and a runner from secrets; the same validated startup sequence and the
  same core run. All operational logic (OAuth, JSON mapping, error classification,
  point-in-time filtering, cadence, fail-safe halt) is unit-tested with fakes and no
  network. Swapping to a real HTTP client or a second data provider is a port
  implementation.
- **Harder / obligations:** the concrete Upstox endpoint/field mapping remains
  **unverified against the live API** and must be validated against Upstox v2 (sandbox
  or a real credential) before any real-money session — this is the single deferred,
  clearly-isolated surface. The `DailyAfterCloseSchedule` assumes a naive
  every-weekday cadence until a real NSE trading-calendar (holidays, special sessions)
  is wired (doc 02 calendar component, deferred). The Upstox `refresh_session()` step
  stays adapter-specific: the bootstrap invokes it pre-market for an Upstox broker,
  while `preflight()`'s neutral `positions()` probe remains the mode-agnostic safety
  net (a stale token surfaces as `BrokerAuthError`).

## Addendum — live wire-format verification (market-data path verified)

The market-data read path was cross-checked against the official Upstox v2 Python SDK and
then exercised against the live venue (`scripts/verify_upstox.py`, stage 1). The following
was confirmed and three genuine bugs were fixed:

- **Endpoint/envelope/candle layout confirmed live.** `GET
  /v2/historical-candle/{key}/day/{to}/{from}` returns `{"status":"success","data":
  {"candles":[...]}}`; each candle row is `[ISO-8601 timestamp, O, H, L, C, volume, OI]`
  (7 fields; the adapter reads 0-5, ignores OI). Timestamps carry `+05:30`. Historical
  candles need **no** authorization.
- **Bug 1 - Cloudflare User-Agent block.** `api.upstox.com` sits behind Cloudflare, which
  rejects Python's default `Python-urllib/x` UA with `403 Error 1010`. `UrllibHttpClient`
  now sends an honest product UA (`algroww-quant/x`) unless the caller sets one. This
  blocked *all* live calls, data and orders.
- **Bug 2 - day-interval range cap.** The `day` interval rejects spans wider than ~1 year
  (`400 UDAPI1148`). `UpstoxMarketData` now fetches in `<=300`-day windows and concatenates;
  windows are non-overlapping so the duplicate guard stays meaningful.
- **Bug 3 - field-name/timestamp mismatches.** Position/trade rows use `tradingsymbol`
  (one word), and `exchange_timestamp` is an ISO-8601 string, not epoch-millis — both fixed
  in `upstox_transport.py`.

Still deferred (never live-exercised): the **order-placement and account** paths
(`place_order`, `poll_fills`, `positions`) and the **OAuth token-exchange** flow. These were
cross-checked field-by-field against the SDK but require a funded credential to confirm.
`scripts/verify_upstox.py` gates them behind `--check-account` (read-only) and
`--place-test-order --i-understand-this-places-a-real-order`.
