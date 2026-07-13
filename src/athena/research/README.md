# `athena.research`

Research & knowledge ring (docs 07/08/10/11): orchestration, memory, analysis, and the AI surface.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Research Engine (gated lifecycle), Experiment Manager (immutable ledger + knowledge base + hypothesis registry), Analytics (versioned metrics), Live-vs-Expected Surveillance, AI Integration Surface.

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.

**Present (Phase 1 slice):** `analytics` (doc 11) — the read-only, versioned metric layer over immutable run substrate. It exposes the `RunSubstrate` read-only view (with the `EquityPoint` value type and the `InMemorySubstrate` reference), metric identity/value types (`MetricId`, `MetricValue`), the `Metric` port, the `MetricRegistry` (one identity, one definition), the `AnalyticsEngine` and reproducible `MetricReport`, and the version-aware `compare`. Reference metrics: `TotalReturn`, `MaxDrawdown`, `AnnualizedVolatility`, `SharpeRatio`, `TotalCharges`, `CostDrag`, `Turnover`, and the tax-aware / holding-duration-aware `PreTaxRealizedReturn` / `PostTaxRealizedReturn` (FIFO `realized_lots` + injected `TaxModel` / `FlatRateTaxModel`, redeeming the promissory notes of docs 02/03). Analytics is read-only over the ledger substrate, never a source of truth, and its absence degrades insight, never correctness or safety (doc 11 §1, §7).

