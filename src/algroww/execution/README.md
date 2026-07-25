# `algroww.execution`

Execution ring (doc 06): thin, broker-agnostic acting on risk-approved targets.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Execution Engine and the Broker Layer (broker-agnostic contract) with adapters (Simulated Broker, Upstox, future). Broker-specific detail is confined to adapters.

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.

**Present (Phase 1 slice):**
- `primitives` — the leaf market enums `OrderSide` and `Segment` (delivery / intraday), shared by the cost models and the order types.
- `broker` — the broker-agnostic `Broker` port (`submit` / `execute_pending`), the `Order`/`Fill` value types (a `Fill` carries its statutory `charges`), and the `SimulatedBroker` adapter realising decide-on-close / fill-at-next-open. The adapter owns *realistic fill/cost simulation* (doc 01 §4.10): it consumes an injected `SlippageModel` and `CostModel` and stamps each fill's price and charges.
- `costs` — the pluggable, versioned Indian-market realism models (doc 03 §8): `SlippageModel` (`NoSlippage`, `FixedBpsSlippage`), `CostModel` (`ZeroCostModel`, `StatutoryCostModel` over a configurable `StatutoryChargeSchedule` covering STT/exchange/stamp/SEBI/GST/brokerage by segment and side), and `classify_gain` — the holding-duration-aware LTCG/STCG surface that Analytics (doc 11) consumes for tax-aware metrics.

**Present (Phase 4 slice — paper & controlled live execution, doc 06, ADR-0005):**
- `broker` (enriched) — the `Broker` port now also exposes `positions()` (the broker is the source of truth for actual holdings, doc 06 §6), `has_pending()` / `unfilled()`, and a declared `capabilities` (`BrokerCapabilities`: GTT/cover/bracket flags, all `False` on a minimal adapter). `SimulatedBroker` tracks a position book from the fills it generates.
- `engine` — the first-class `ExecutionEngine` (execution ring): the single shared routing path across all modes. It diffs the risk-approved target against `broker.positions()` (a neutral `Mapping[Symbol, int]`, no domain import), emits plain market orders that realise the target, reconciles intended-vs-actual as a loud event, obeys a read-only `KillSwitchState` port independently of the risk gate, and fails safe on any `BrokerError` — the backtest, paper, and live drivers all route through it (ADR-0005).
- `paper` — the `PaperBroker` adapter: fills against a live/real-time feed under a live clock, committing no real capital, by delegating to the shared `SimulatedBroker` fill core — so research↔paper parity is a structural fact, not a re-verified property (doc 06 §5.3).
- `upstox` — the first live-adapter scaffold: `UpstoxBroker` over an injected `UpstoxTransport` seam (all venue I/O hidden), translating a vendor-neutral `TransportError`/`TransportFailure` into the neutral `BrokerError` taxonomy, owning the pre-market OAuth `refresh_session` (fail-safe halt on a stale/absent token), and declaring GTT/cover/bracket as adapter-only capabilities. Validated against the shared contract suite with a fake transport; the concrete HTTP/WebSocket + credential binding is a deferred, decision-free implementation of `UpstoxTransport` (doc 06 §5.2).


