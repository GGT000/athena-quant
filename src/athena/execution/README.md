# `athena.execution`

Execution ring (doc 06): thin, broker-agnostic acting on risk-approved targets.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Execution Engine and the Broker Layer (broker-agnostic contract) with adapters (Simulated Broker, Upstox, future). Broker-specific detail is confined to adapters.

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.

