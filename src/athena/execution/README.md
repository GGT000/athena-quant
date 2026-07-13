# `athena.execution`

Execution ring (doc 06): thin, broker-agnostic acting on risk-approved targets.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Execution Engine and the Broker Layer (broker-agnostic contract) with adapters (Simulated Broker, Upstox, future). Broker-specific detail is confined to adapters.

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.

**Present (Phase 1 slice):**
- `primitives` — the leaf market enums `OrderSide` and `Segment` (delivery / intraday), shared by the cost models and the order types.
- `broker` — the broker-agnostic `Broker` port (`submit` / `execute_pending`), the `Order`/`Fill` value types (a `Fill` carries its statutory `charges`), and the `SimulatedBroker` adapter realising decide-on-close / fill-at-next-open. The adapter owns *realistic fill/cost simulation* (doc 01 §4.10): it consumes an injected `SlippageModel` and `CostModel` and stamps each fill's price and charges.
- `costs` — the pluggable, versioned Indian-market realism models (doc 03 §8): `SlippageModel` (`NoSlippage`, `FixedBpsSlippage`), `CostModel` (`ZeroCostModel`, `StatutoryCostModel` over a configurable `StatutoryChargeSchedule` covering STT/exchange/stamp/SEBI/GST/brokerage by segment and side), and `classify_gain` — the holding-duration-aware LTCG/STCG surface that Analytics (doc 11) consumes for tax-aware metrics.

