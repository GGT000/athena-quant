# Project Algroww — Roadmap

> **Document ID:** `docs/99_ROADMAP.md`
> **Status:** Living document (updated as milestones are reached)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` §12 (philosophical sequencing), and all subsystem design docs (`01`–`11`)

This is the operational roadmap for Project Algroww. It promotes the philosophical phase sequencing from `00_PROJECT_SPEC.md` §12 into the single place where **dated commitments, active milestones, and progress tracking** live.

**Division of responsibility (to avoid drift):**
- **`00_PROJECT_SPEC.md` §12** owns the *philosophy and ordering* of the phases — *why* the sequence is what it is. It is constitutional and changes rarely.
- **This document (`99_ROADMAP.md`)** owns *milestones, status, and any dated commitments* — the *when* and *how far along*. It is expected to change often.

If the two ever disagree on **ordering or intent**, `00` §12 prevails. This document may add detail and dates but must not contradict the constitution's sequencing.

---

## Phase Sequence

The ordering reflects the core philosophy: **the research and validation machinery is built before execution**, because executing on un-validated research is the most expensive mistake the platform could enable.

### Phase 0 — Foundations & Contracts
Establish the layered architecture, the core interfaces (data provider, broker, strategy, risk, storage), dependency-injection conventions, configuration, and the experiment-ledger skeleton. Establish the `src/` package structure per `01_SYSTEM_ARCHITECTURE.md` §9. Nothing trades; everything that follows depends on these seams being right.

### Phase 1 — Reproducible Research Core
Build the data access layer (NSE equities/ETFs/indices), the instrument master and corporate-action handling (four-store model, doc 02), the feature engine, and a deterministic backtesting engine with realistic Indian-market cost modeling (doc 03). Deliver honest single-strategy backtests with full reproducibility.

### Phase 2 — Validation & Knowledge
Add walk-forward/out-of-sample validation, multiple-testing accounting, the research lifecycle manager (Research Engine), and the permanent knowledge base (Experiment Manager). Make statistical honesty and knowledge preservation the default.

### Phase 3 — Multi-Strategy & Portfolio
Support many concurrent strategies, portfolio construction/optimization across them, and a unified risk layer (doc 05). Capital allocation across strategies becomes a first-class research question.

### Phase 4 — Paper & Controlled Live Execution
Implement the Upstox broker adapter and the simulated broker, the Live Runtime driver (doc 01 §4.13), paper trading, and gated promotion to small live capital with full monitoring and kill-switches (doc 06).

### Phase 5 — Surveillance & Automation
Continuous live-vs-expected monitoring, automated decay detection, and automation of the mechanical parts of the research loop.

### Phase 6 — Advanced Research & ML
Machine-learning-driven feature discovery and modeling, deeper AI participation in hypothesis generation, and broadened instrument coverage.

### Phase 7 — Derivatives Expansion
Futures and then options, with the lot-size, expiry, and margin machinery they require — added as new instrument adapters and strategy types against the existing contracts, not as a rewrite.

---

## Designed-for, Deferred (post-v1 capabilities)

These are acknowledged now so they are not invented ad hoc later; none is a v1 deliverable, and each fits the existing contracts rather than requiring a redesign:

- **Regulatory & bookkeeping surfaces.** A solo Indian-market operator will eventually need **contract-note ingestion and reconciliation** against Algroww's ledger, **capital-gains reporting** (LTCG/STCG), and **audit trails** suitable for SEBI/ITR purposes. The groundwork already exists: the cost-model contract is segment- and holding-duration-aware (doc 03 §8), Analytics computes tax-aware total return (doc 11), and the ledger is immutable and auditable (doc 07). These become a reconciliation/reporting capability layered on top — not a change to the core.
- **Resilience: secondary live-data path.** A broker-independent fallback data provider to decouple the live-data edge from the execution broker (the Upstox coupling caveat, docs 02 §2 / 06 §5.3).
- **Corporate-action election policy.** Live/backtest handling of elective actions (rights/buyback/OFS/merger elections) beyond the v1 neutral baseline (doc 02 §5.4).

---

## Documentation Milestones

The architecture documentation lineage (design phase, preceding implementation):

- [x] `00_PROJECT_SPEC.md` — constitution
- [x] `01_SYSTEM_ARCHITECTURE.md` — blueprint
- [x] `02_DATA_ARCHITECTURE.md` — data layer
- [x] `03_BACKTESTING_ARCHITECTURE.md` — backtesting & simulation
- [x] `04_STRATEGY_AND_FEATURE_ARCHITECTURE.md` — feature & strategy
- [x] `05_PORTFOLIO_AND_RISK_ARCHITECTURE.md` — portfolio & risk
- [x] `06_EXECUTION_AND_BROKER_ARCHITECTURE.md` — execution & broker
- [x] `07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md` — experiment ledger & knowledge base
- [x] `08_RESEARCH_LIFECYCLE_ARCHITECTURE.md` — Research Engine / lifecycle orchestration
- [x] `09_PLATFORM_SERVICES_ARCHITECTURE.md` — configuration, logging, monitoring, infrastructure, database
- [x] `10_AI_INTEGRATION_ARCHITECTURE.md` — AI integration surface
- [x] `11_ANALYTICS_ARCHITECTURE.md` — analytics, metric versioning, tax-aware metrics

**The architecture design phase is complete.** Implementation begins with **Phase 0 — Foundations & Contracts**.

---

*This roadmap is a living document. Dated commitments and progress updates belong here; the philosophical ordering that governs it lives in `00_PROJECT_SPEC.md` §12.*
