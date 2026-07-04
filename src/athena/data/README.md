# `athena.data`

Data access ring (doc 02): provider-agnostic, point-in-time, survivorship-free data.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Data Engine, Data Providers (adapters), Instrument Master, Corporate Actions Service, Trading Calendar Service, Market Data Store (four-store model).

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.

