# Project Algroww — Data Architecture

> **Document ID:** `docs/02_DATA_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (data layer)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint)
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Data Engine, Data Providers, Instrument Master, Corporate Actions, Trading Calendars, market-data persistence

This document specifies the **data layer** of Algroww — the foundation on which every other subsystem stands. It answers one question: **how does Algroww acquire, normalize, correct, store, and serve market data such that every result built on it is honest and reproducible?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no concrete schemas with column types — those belong to the implementation phase that descends from this document. Where this document conflicts with `01_SYSTEM_ARCHITECTURE.md` or `00_PROJECT_SPEC.md`, the higher document prevails until amended.

---

## 1. Why the Data Layer Comes First

Every downstream subsystem — Feature Engine, Strategy Engine, Portfolio Engine, Risk Engine, Backtesting Engine — consumes data and nothing produces value upstream of it. This has a hard consequence: **a defect in the data layer silently invalidates every result above it.** A lookahead leak, a missed stock split, a survivorship-biased universe, or a wrong trading-calendar assumption does not crash anything; it produces a beautiful, confident, wrong backtest that the researcher may then trade on.

The data layer is therefore where Algroww spends its correctness budget most heavily. The three guarantees this document exists to enforce are:

1. **Point-in-time correctness** — every query is answerable as "what was knowable at time *t*?", and expressing a lookahead is hard, not merely discouraged.
2. **Survivorship-free universes** — the instrument universe at any historical date includes instruments that have since been delisted, merged, or renamed.
3. **Corporate-action correctness** — splits, bonuses, dividends, and symbol changes are handled so that price/volume series are continuous and economically faithful.

If these three hold, the research platform above can be trusted. If any fails, nothing above can be.

---

## 2. Scope and Phasing Decisions

To maximize research velocity without locking the architecture, the data layer is delivered narrow-first and designed to generalize. These are deliberate v1 scope decisions; the **contracts are designed for the full vision**, while the **first implementations cover a focused slice**.

**v1 (first implementation):**
- **Market:** NSE only.
- **Instruments:** Cash **equities + ETFs**, plus index instruments (used for universe definition and benchmarking). Equities and ETFs together match the goal of systematic stock/ETF selection while keeping scope manageable. Futures and options remain contract-supported but out of v1.
- **Granularity:** End-of-day (daily) OHLCV bars. Daily data covers the majority of intended research strategies and avoids premature complexity in storage and calendar handling. Intraday is contract-supported but out of scope for the first milestone.
- **Historical data sources:** **NSE Bhavcopy** (official end-of-day files) as the primary source of record, with **Yahoo Finance** as a secondary/cross-check source. Both are free and broker-independent, which suits research and keeps the data layer decoupled from any broker. Each is a Provider adapter behind the standard contract, and the two are combined via the reconciliation policy (Section 9).
- **Live data source:** **Upstox WebSocket**, introduced when paper/live trading comes online. It is a live-mode Provider adapter behind the same Data Engine contract, chosen because Upstox is the intended execution broker; it does **not** make the data layer broker-dependent (the contract remains broker-agnostic; only this adapter knows Upstox).
  - **Operational coupling caveat (honest disclosure).** In v1, the live *data* edge and the live *broker* edge (doc 06) are **both Upstox**. The **contracts** are fully independent — either could be swapped without touching the core — but at the operational level the two live edges share a single vendor and single point of failure: an Upstox outage or account issue degrades both live data and execution simultaneously. This coupling has *not* been engineered away; only contract-level decoupling has. Resilience — a **secondary live-data provider** and a fallback path independent of the broker — is **designed-for** (the provider contract permits it) but is a deliberate later-phase concern, not a v1 guarantee.
- **History depth:** As deep as Bhavcopy/Yahoo reliably supply, including delisted names where obtainable.

**Universe definition (v1).** Rather than the unbounded "all NSE stocks," the v1 universe is defined explicitly via point-in-time index membership held in the Instrument Master:

```
V1 Universe
  Primary:
    - Nifty 500
  Secondary:
    - Nifty Midcap 150
    - Nifty Smallcap 250
```

These are resolved *as of* a historical date (survivorship-free), so backtests use the constituents that were actually in each index then, not today's. ETFs are included as a distinct instrument type within the tradable universe.

**Designed-for (contracts must not preclude):**
- BSE and additional exchanges/segments.
- Futures and options (with lot-size, expiry, and margin metadata).
- Intraday granularities (minute/tick) and the storage/calendar implications they carry.
- Additional simultaneous data providers beyond Bhavcopy/Yahoo, with reconciliation.
- Fundamentals and alternative datasets.

**The rule:** v1 narrowness lives only in *implementations and configuration*, never in *contracts*. No interface may assume NSE-only, equities-only, daily-only, or any specific provider. This is the constitution's "no assumption of singularity" applied to data.

---

## 3. Subsystem Boundaries Within the Data Layer

The data layer is composed of several cohesive components, each with one responsibility. They map onto the Data Access ring of `01_SYSTEM_ARCHITECTURE.md`.

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Data Engine** | The single provider-agnostic, point-in-time interface to all data. Orchestrates the other components and serves the core domain. | Expose vendor quirks upward; return future-leaking data; compute features. |
| **Data Providers** | Vendor-specific adapters that translate one external source into Algroww's canonical types. | Be referenced by any core subsystem directly; impose native formats upward; assume they are the only provider. |
| **Instrument Master** | The canonical, point-in-time registry of every instrument (including delisted/renamed), with identity and metadata. | Drop historical instruments; conflate identity across symbol reuse. |
| **Corporate Actions Service** | The authoritative, independently-ingested record of splits, bonuses, dividends, symbol changes; the derived adjustment factors; and the construction of adjusted series. | Infer actions from price jumps; apply adjustments using information from after the event in a point-in-time query. |
| **Trading Calendar Service** | Exchange/segment trading sessions, holidays, and the definition of a valid bar timestamp. | Assume a single calendar; ignore segment-specific sessions. |
| **Market Data Store** | Persistence of the four artifacts (Raw OHLCV, Corporate Actions, Adjustment Factors, Adjusted OHLCV) behind a storage contract, versioned by reference. | Leak storage technology upward; contain business logic; store adjusted prices as the only copy. |
| **Ingestion & Validation Pipeline** | Fetching from providers, normalizing, validating, reconciling, and landing data into the store. | Silently accept anomalous data; mutate already-published historical data without versioning. |

The **Data Engine is the only component the core domain talks to.** Everything else is internal to the data layer and reachable only through the Data Engine's contract.

---

## 4. Core Concepts and the Point-in-Time Model

### 4.1 The two time axes
All data carries two distinct notions of time, and conflating them is the root cause of lookahead bugs:

- **Event time** — the time the data *describes* (e.g., the trading day a bar represents).
- **Knowledge time** (a.k.a. as-of / ingestion time) — the time at which Algroww *could have known* that data (e.g., when a corporate action was announced/effective, when a late correction arrived, when a delisting was recorded).

A point-in-time query is parameterized by **both**: "give me the data describing event time ≤ T, as it was known at knowledge time ≤ T." The Data Engine contract makes the as-of knowledge time an explicit, first-class parameter of historical access. **Defaulting to "latest knowledge" is the lookahead trap**, so the research path always supplies an as-of bound.

### 4.2 Bitemporal records
Corrections and restatements are common (a vendor revises a bar, a corporate action is amended, a delisting is backdated). Records are therefore treated as **bitemporal**: a given event-time fact may have multiple knowledge-time versions. A point-in-time query selects the version that was current as of the requested knowledge time — never a later correction. This is what lets a backtest faithfully reproduce "what the researcher would actually have seen on that day."

### 4.3 Identity vs. symbol
A tradable symbol (e.g., a ticker) is **not** a stable identity. Symbols are reused, renamed, and reassigned. The Instrument Master assigns a **stable internal instrument identity** that persists across symbol changes, mergers, and relistings. All data is keyed on the stable identity; symbols are time-bounded attributes that resolve to an identity *as of a knowledge time*. Without this, a renamed company silently splices two different entities' histories together.

---

## 5. Component Specifications

### 5.1 Data Engine
**Purpose.** Present one provider-agnostic, point-in-time interface to market data, instrument metadata, corporate actions, and (future) fundamentals. It is the port the Feature Engine and Backtesting Engine depend on.

**Owns.**
- The canonical data access contract, with as-of knowledge time as an explicit parameter.
- Orchestration of the Instrument Master, Corporate Actions Service, Trading Calendar, and Market Data Store to satisfy a query.
- Construction of adjusted/unadjusted series on demand, faithful to the requested knowledge time.
- Reconciliation policy when multiple providers exist.

**Guarantees (invariants).**
- Every returned series is point-in-time correct for the requested as-of time.
- Universes returned for a historical date are survivorship-free.
- Corporate actions are applied consistently and reproducibly.
- The same query with the same as-of time always returns the same result (determinism).

**Never.** Fetches from a vendor directly (it uses Providers); exposes vendor formats; computes features/indicators; knows about strategies, portfolios, or execution.

### 5.2 Data Providers (adapters)
**Purpose.** Adapt one external source (a vendor API, official exchange files such as bhavcopy, a broker's historical endpoint) to the Data Engine's canonical types.

**Owns.** Authentication, request shaping, rate-limit handling, pagination, retry/backoff, and translation of native formats into Algroww's canonical normalized records (including mapping native symbols to candidate identities for the Instrument Master to resolve).

**Contract shape (described, not coded).** A provider advertises *what it can supply* (which instruments/segments, which granularities, which history depth, whether it carries corporate actions) and answers normalized fetch requests for raw bars, instrument listings, and corporate-action events. It reports gaps and failures explicitly rather than fabricating data.

**Never.** Is imported by any core subsystem; leaks its native schema; assumes singular existence; performs adjustment math (it supplies raw facts and action events; the Corporate Actions Service owns adjustment).

**v1 providers.** Two concrete providers: **NSE Bhavcopy** (primary source of record for NSE daily equities/ETFs/indices and corporate actions) and **Yahoo Finance** (secondary/cross-check). Each satisfies the same provider contract, validated by a shared **provider contract test suite**, so any future provider is a drop-in. The **Upstox WebSocket** live adapter is added later for paper/live mode behind the same contract.

> **Yahoo Finance scope caveat (be honest about what it can and cannot do).** Yahoo's `*.NS` coverage is weak in exactly the places Algroww claims to defend: delisted names are largely absent, corporate-action history is incomplete, and Nifty Midcap/Smallcap deep history is patchy — and Yahoo typically exposes *already-adjusted* prices, which would smuggle in lookahead if trusted for point-in-time work. Yahoo is therefore treated as a **sanity cross-check for surviving large-caps only**, *not* a legitimate source across the full universe. It must never be relied on for delisted-name coverage, survivorship-free universes, or authoritative corporate actions — those come from Bhavcopy archives and the NSE Corporate Actions feed. The provider contract's "what it can supply" advertisement (above) is where this narrow scope is declared.

### 5.3 Instrument Master
**Purpose.** Be the canonical, point-in-time registry of every instrument Algroww has ever known, including delisted, merged, and renamed names — the primary defense against survivorship bias.

**Owns.**
- Stable internal instrument identities.
- Time-bounded attributes per identity: symbol(s), name, exchange, segment, instrument type, listing date, delisting date, lot size (for future derivatives), and index memberships over time.
- **Point-in-time surveillance status** per identity: membership in NSE surveillance regimes — **Trade-to-Trade (T2T)**, **ASM** (Additional Surveillance Measure), and **GSM** (Graded Surveillance Measure), including the grade/tier — as time-versioned facts. These materially change tradability (T2T = delivery-only, no intraday; ASM/GSM = higher margins, price bands, periodic-call auctions, or restrictions) and are common in the midcap/smallcap universe, so they are first-class instrument metadata consumed by the backtester's fill-feasibility model (doc 03 §8).
- Resolution of "what was the universe / what did this symbol mean / what was its surveillance status, as of knowledge time T?"

**Guarantees.** A universe query for a historical date returns exactly the instruments that were live and listed then — not today's survivors. Symbol→identity resolution respects knowledge time so reused tickers never cross-contaminate histories.

**Never.** Discards historical instruments; collapses two identities that merely shared a symbol at different times; assumes a single exchange or segment.

### 5.4 Corporate Actions Service
**Purpose.** Treat corporate actions as a **first-class, independently-ingested data source** — not a by-product of price data — and own the authoritative, bitemporal record of actions plus the **adjustment factors** derived from them.

**Owns.**
- The event record for splits, bonuses, dividends, rights, symbol/identity changes, mergers, and delistings — each with both event time and knowledge time. In v1 this is sourced from the **official NSE Corporate Actions feed** as its own Provider, ingested **independently of OHLCV**.
- The **adjustment factor series** per instrument: the cumulative multiplicative factors derived from actions that convert raw prices/volumes into a continuous adjusted series. Factors are themselves bitemporal (an as-of-K factor uses only actions known by K).
- The adjustment policy/methodology that combines raw bars + factors into adjusted series — pluggable so alternative methodologies (e.g., dividend-included vs. price-only adjustment) can be added later.
- The guarantee that any adjusted view visible at knowledge time T uses only actions/factors known by T.

**Why this matters.** A 1:2 split halves the raw price overnight. Without adjustment, a strategy sees a fake -50% return; with naive (full-history) adjustment applied to a point-in-time query, the backtest "knows" about a split before it was announced — a subtle lookahead. Ingesting actions independently and deriving explicit factors makes both failure modes impossible *and* makes the adjustment auditable and reproducible (you can see exactly which factor was applied and why).

**Never.** Applies an action's adjustment to data dated before that action was knowable; derives actions implicitly by inferring them from price jumps (they are ingested as authoritative facts); bakes adjustment irreversibly into stored raw data (raw, actions, and factors are stored separately so any as-of view can be reconstructed).

**Elective actions require a *policy*, not just an adjustment (designed-for).** Some corporate actions are not merely price/quantity adjustments — they require the *holder to elect* an action, and a backtest must model that election. Rights issues (subscribe or renounce), buybacks (tender vs. open-market participation), Offer-for-Sale (OFS) participation, schemes of arrangement, and mergers with cash-plus-stock consideration all fall here. Treating these as pure adjustable facts (as the base adjustment machinery does) is insufficient. Algroww therefore reserves a **corporate-action policy** as a designed-for extension: a pluggable decision (default: the neutral/non-participating baseline — e.g., renounce rights, do not tender) that lives adjacent to the strategy contract or as a portfolio construction constraint (doc 05), *not* inside the ingest-and-adjust path. The Corporate Actions Service supplies the *facts and the election options*; the *policy* that responds to them is a separate, testable concern. v1 may implement only the neutral baseline, but the data model records enough (action type, terms, election window) for a policy to be added without redesign.

**Dividend tax treatment (feeds Analytics).** Post-2020, Indian dividends are taxable in the holder's hands (with TDS at source). The price-only vs. total-return adjustment methodology (below and §5.6) governs *price series*; separately, the recorded dividend facts must retain enough detail (gross amount, ex-date, knowledge time) that **Analytics (doc 11) can compute both pre-tax and post-tax total return**. This matters for live P&L reconciliation: without post-tax total return, realized live P&L will diverge from a pre-tax backtest by the TDS/dividend-tax amount. The data layer owns the *facts*; Analytics (doc 11) owns the *tax-aware metric*; the two must not be conflated.

### 5.5 Trading Calendar Service
**Purpose.** Define valid trading sessions, holidays, and bar timestamps per exchange and segment.

**Owns.** Per-exchange/segment session definitions, holiday lists over time, and the canonical notion of "a valid bar for date D on exchange E." For future intraday, it owns intraday session boundaries (including special sessions like muhurat trading).

**Why this matters.** Calendar errors create phantom bars on holidays, misaligned series across instruments, and incorrect return horizons. Multi-instrument features silently corrupt when calendars are assumed rather than authoritative.

**Never.** Assumes a single global calendar; hardcodes a fixed holiday list; ignores segment differences.

### 5.6 Market Data Store
**Purpose.** Persist normalized, bitemporal time-series behind a storage contract, optimized for the access patterns the research layer needs (read broad universes over long histories).

**Owns.** The mapping from canonical data concepts to physical storage; data-version references so a result can name the exact data snapshot that produced it; integrity of published historical data.

**The four-store model.** Market data is persisted as four distinct, separately-stored artifacts so that adjusted prices are always a *derived, reproducible* product rather than an opaque stored number:

```
  Market Data
   ├── Raw OHLCV          (source of record — exactly as the exchange reported it; never mutated)
   ├── Corporate Actions  (independently ingested authoritative events; bitemporal)
   ├── Adjustment Factors (derived from actions; the explicit multipliers; bitemporal)
   └── Adjusted OHLCV      (derived = Raw × Factors under a chosen methodology; regenerable)
```

- **Raw OHLCV is the immutable source of record.** It is stored exactly as reported and is never adjusted in place. Corrections append new knowledge-time versions; they never overwrite.
- **Corporate Actions and Adjustment Factors are stored as first-class series**, not hidden inside the price store. Anyone can inspect exactly which factor applied on which date and trace it to the action that produced it.
- **Adjusted OHLCV is a derived artifact.** It may be **materialized/cached** during preprocessing for research and backtesting velocity, but it is always fully reconstructable from Raw × Factors under a stated methodology and as-of knowledge time. Because it is derived, multiple adjustment methodologies can coexist later without touching raw data.

This separation is the storage-level enforcement of the no-lookahead and reproducibility guarantees: research can consume fast pre-adjusted series, while every adjusted number remains auditable back to raw prices and explicit factors.

**Storage shape (described, not chosen here).** Time-series keyed by stable instrument identity and event time, with knowledge-time versioning; the four artifacts above plus instrument metadata and calendars, all behind interfaces. The concrete technology (columnar files, a time-series DB, etc.) is an implementation decision deferred to the build phase, chosen against the access patterns and kept swappable.

**Never.** Leaks its technology upward; embeds business logic; mutates raw/published historical facts in place (corrections create new knowledge-time versions, preserving reproducibility); stores adjusted prices as the only copy (raw + factors must always allow regeneration).

### 5.7 Ingestion & Validation Pipeline
**Purpose.** Move data from providers into the store, normalized, validated, reconciled, and versioned.

**Owns.** Scheduling/orchestration of fetches; normalization into canonical types; the **data-quality validation gate**; reconciliation across providers; and versioned landing into the store.

**Validation gate (representative checks).** Before any data is published it must pass checks such as: calendar conformance (no bars on non-trading days, no missing trading days without an explicit gap record), price/volume sanity (non-negative, within plausible bounds, OHLC internal consistency), corporate-action consistency (large unexplained jumps cross-checked against known actions), identity resolution success, and duplicate/overlap detection. **Failures halt publication and alert (fail loudly in research)** rather than landing suspect data.

**Never.** Silently accepts or "fixes" anomalous data without an explicit, recorded decision; overwrites published history without creating a new knowledge-time version; lands data that failed validation.

---

## 6. Data Flow: Ingestion Path

How raw external data becomes trustworthy, queryable history. **Price data and corporate actions are ingested on independent paths** and only meet when adjustment factors are derived.

```
  PRICE PATH                                   CORPORATE-ACTION PATH
  ──────────                                   ─────────────────────
  NSE Bhavcopy / Yahoo Finance                 NSE Corporate Actions feed
        │                                              │
        ▼                                              ▼
  Price Provider adapter                        Corp-Action Provider adapter
   → normalized Raw OHLCV                         → normalized action events
        │                                              │  (bitemporal)
        ▼                                              ▼
  Ingestion & Validation Pipeline ◀──────────────┘
        │   • normalize to canonical types
        │   • resolve symbols → stable instrument identity (Instrument Master)
        │   • validation gate (calendar, sanity, action-consistency, dedupe)
        │   • reconcile price providers (Bhavcopy precedence, Yahoo cross-check)
        │   • derive Adjustment Factors from actions; (optionally) materialize Adjusted OHLCV
        ▼
  Market Data Store  (bitemporal, versioned)
   ├── Raw OHLCV  ├── Corporate Actions  ├── Adjustment Factors  └── Adjusted OHLCV (derived)
        │
        ▼
  Instrument Master / Corporate Actions / Calendar updated with new knowledge-time facts
```

Properties: price and actions are independent sources of record; actions are authoritative facts (never inferred from price jumps); validation precedes publication; identity is resolved at ingestion; adjustment factors are derived and stored explicitly; adjusted OHLCV is a regenerable derived artifact; corrections append new knowledge-time versions rather than overwriting; every landed batch is versioned so downstream results can reference an exact snapshot.

---

## 7. Data Flow: Serving Path (Point-in-Time Query)

How the core domain obtains data, in both research and live modes.

```
  Caller (Feature Engine / Backtesting Engine) asks Data Engine:
     "series for universe U, event time ≤ T, as known at knowledge time ≤ K,
      adjusted|unadjusted"
        │
        ▼
  Data Engine:
     1. Instrument Master → resolve universe U as of K (survivorship-free)
     2. Market Data Store → fetch raw bars for those identities, event ≤ T,
        selecting the knowledge-time version current as of K (bitemporal)
     3. Corporate Actions Service → apply only actions known by K (if adjusted)
     4. Trading Calendar → align/validate timestamps across instruments
        │
        ▼
  Deterministic, point-in-time, survivorship-free, action-correct series
```

In **backtest mode**, the Backtesting Engine advances its simulated clock and, at each step, sets K = the simulated "now" — so the strategy can only ever see what was genuinely knowable then. In **live mode**, K is the wall-clock now. The same Data Engine contract serves both; only who sets K differs. This is the data-layer expression of research/production parity.

---

## 8. The Three Guarantees, Enforced Architecturally

These guarantees are not left to researcher discipline; they are designed into the structure and enforced by tests.

- **Point-in-time correctness.** As-of knowledge time is a mandatory parameter on historical access; the bitemporal store selects the correct version; the backtester binds K to its simulated clock. Property-based and golden tests assert that no query can surface a fact dated after K. "Latest" access is an explicit, separate, non-research affordance.

- **Survivorship-free universes.** Universe resolution always goes through the Instrument Master's point-in-time membership, which retains delisted/merged names. Tests assert that a historical universe contains known-delisted instruments and excludes not-yet-listed ones.

- **Corporate-action correctness.** Raw data and action events are stored separately; adjusted series are reconstructed per query under the knowledge-time bound. Tests assert continuity across known splits/bonuses and assert that an action is invisible before its knowledge time.

A violation of any of these is treated as a **data-layer bug of the highest severity**, because it corrupts everything above silently.

---

## 9. Multiple Providers and Reconciliation

v1 ships **two** providers (NSE Bhavcopy and Yahoo Finance), and the contract assumes more may follow. When providers supply overlapping data, the Data Engine applies a **reconciliation policy** owned at the data layer:

- A configured **trust/precedence ordering** decides which source wins for a given field/segment. In v1, **NSE Bhavcopy is the source of record** (authoritative for official OHLCV and corporate actions) and **Yahoo Finance is the secondary/cross-check**; on conflict, Bhavcopy wins unless it is missing, in which case Yahoo fills the gap (with provenance recorded).
- **Cross-checks** flag disagreements beyond tolerance (e.g., Yahoo's price differing materially from Bhavcopy's on the same day); material conflicts are recorded and can halt publication via the validation gate.
- Each datum retains **provenance** (which provider supplied it) so disagreements are auditable and a provider can be retroactively distrusted.

This keeps "swap or add a data vendor" an adapter-plus-configuration change, never a core change — directly serving the architecture's multi-provider requirement.

---

## 10. Reproducibility and Data Versioning

The constitution requires that any result be re-derivable from its recorded inputs. The data layer is where that promise is kept on the data side:

- **Snapshots are referenceable.** The store exposes versioned references such that an experiment can record "produced against data snapshot V." Because history is bitemporal and corrections append rather than overwrite, snapshot V remains reconstructable even after later corrections arrive.
- **Knowledge time is recorded.** An experiment records both the event-time range and the as-of knowledge time it used, so the exact data view is reproducible.
- **The Experiment Manager links to data versions.** Every recorded backtest references the data snapshot and as-of bound it consumed; this is the join between this document and `01`'s Experiment Manager.

The litmus test: *given a backtest from a year ago, can the exact data it saw be reconstructed today?* The bitemporal, versioned, append-only design must make the answer "yes."

---

## 11. Indian-Market Specifics (Isolated, Not Pervasive)

Indian-market detail is confined to the data layer so the rest of Algroww stays market-agnostic:

- **NSE/BSE segments and sessions** live in the Trading Calendar Service.
- **Corporate-action density** (splits, bonuses, dividends, rights common in Indian equities) is owned by the Corporate Actions Service.
- **Index membership and reconstitution** (Nifty family, sector indices) is time-versioned in the Instrument Master, so historical index universes are correct. **Reconstitutions are pre-announced**, so membership is recorded *bitemporally with both an announcement knowledge time and an effective event time* — a strategy that trades index changes may only act on the announcement once it is knowable, and the universe only actually changes on the effective date. Conflating the two dates is a lookahead bug this model specifically prevents.
- **Symbol reuse and name changes** are absorbed by stable identity resolution.
- **Future derivatives** (lot sizes, expiries, margin) have reserved metadata slots in the Instrument Master so they are an extension, not a redesign.
- **Official sources** (e.g., NSE bhavcopy and corporate-action feeds) are just one kind of Provider adapter behind the standard contract.
- **Bhavcopy availability lag.** The official Bhavcopy is published roughly ~30 minutes after the close (and archive URLs/formats rotate over time). This is irrelevant for historical research, but it constrains **live** operation: a decide-on-close / fill-at-next-open strategy (doc 03) can only finalize its close-based decision once that session's Bhavcopy is available — comfortably before the next open, but the Live Runtime (doc 01 §4.13) must schedule around this lag rather than assume close data is instantaneous. The Bhavcopy adapter declares this availability characteristic so the live scheduler can honor it.
- **Timezone and late holiday changes.** All timestamps are **IST-explicit** (never naive/local-ambiguous), since correct point-in-time semantics depend on unambiguous instants. NSE occasionally **adds or cancels holidays at short notice**; the bitemporal Trading Calendar handles this correctly — a calendar change is a new knowledge-time fact, so a backtest reconstructs the calendar *as it was known then*, and a late change never silently rewrites history. This is called out explicitly because naive calendars are a common, silent source of misaligned series.

Supporting a new segment or eventually a new market is therefore a contained change within these components, never a ripple through the core.

---

## 12. Error Handling and Data Quality Posture

Following the blueprint's "fail loudly in research" rule:

- **Suspect data never silently lands.** The validation gate halts and alerts on anomalies rather than publishing questionable history.
- **Gaps are explicit facts, not silence.** A missing trading day is recorded as a known gap, distinguishable from "no data fetched yet," so downstream code can decide rather than guess.
- **Errors are typed and translated at the adapter boundary.** Provider/transport failures become Algroww's data-error taxonomy; inner subsystems never see vendor-specific errors.
- **Provenance and audit.** Every datum's source and knowledge time are retained so any later-discovered data problem can be traced and scoped.

A wrong-but-plausible number is the enemy; the data layer is engineered to make silence and fabrication impossible and to surface uncertainty loudly.

---

## 13. Testing Strategy for the Data Layer

Because data defects are silent and catastrophic, this layer carries the deepest testing in Algroww:

- **Provider contract tests.** A shared suite every provider implementation must pass, guaranteeing identical behavior at the boundary so providers are truly interchangeable.
- **Point-in-time property tests.** Generated queries assert that no fact dated after the as-of knowledge time can ever surface.
- **Survivorship tests.** Assert historical universes include known-delisted names and exclude not-yet-listed names.
- **Corporate-action golden tests.** Known splits/bonuses/dividends on fixed fixtures produce known continuous series; actions are invisible before their knowledge time.
- **Calendar tests.** No bars on holidays; missing trading days are flagged; multi-instrument alignment is correct.
- **Reconciliation tests.** Conflicting multi-provider fixtures resolve per policy and record provenance and conflicts.
- **Reproducibility tests.** A snapshot reference reconstructs an identical data view after later corrections are added.

These tests *are* the enforcement mechanism for Section 8's guarantees — discipline encoded as failing tests, not as hope.

---

## 14. Decisions Resolved and Still Open

**Resolved (v1 design choices, see Section 2):**
- **Instruments:** NSE equities + ETFs (+ indices for universe/benchmark).
- **Granularity:** Daily OHLCV.
- **Historical providers:** NSE Bhavcopy (source of record) + Yahoo Finance (cross-check).
- **Corporate actions:** treated as a first-class, independently-ingested source; default v1 provider is the **official NSE Corporate Actions feed**. Storage keeps **Raw OHLCV, Corporate Actions, Adjustment Factors, and (derived) Adjusted OHLCV** separately.
- **Live provider:** Upstox WebSocket (added at paper/live phase).
- **Universe:** Nifty 500 (primary); Nifty Midcap 150 + Nifty Smallcap 250 (secondary), resolved point-in-time.

**Still open — deferred to the build phase** (so this design stays stable while details are chosen against real constraints):

1. **Physical storage technology** for the Market Data Store (columnar files vs. time-series DB vs. embedded analytical store), selected against the read-broad-universe / long-history access pattern.
2. **Snapshot/versioning mechanism** concrete form (content-addressed batches, monotonic version ids, etc.).
3. **History backfill depth and delisted-name sourcing** — how far back, and from where, to obtain survivorship-free coverage (Bhavcopy archives, index-reconstitution history, etc.).
4. **Default adjustment methodology** for the derived Adjusted OHLCV (e.g., price-only vs. total-return/dividend-included), noting the design already allows multiple methodologies to coexist.
5. **Intraday timing** — when to turn on the contract-supported-but-deferred intraday capability.

None of these decisions may alter the contracts or invariants defined above; they are implementations behind stable seams.

**Storage-scale reassurance (single-operator).** The bitemporal + append-only + versioned discipline is deliberately conservative, but it does not strain a solo setup: Nifty 500 daily bars over ~30 years is on the order of 500 × ~7,500 trading days × ~50 bytes ≈ **~200 MB base**, plus corrections/versions and the separate corporate-action/factor/adjusted stores — still comfortably within a few GB. Deep history for the full mid/smallcap universe including delisted names remains in the low-GB range. Storage cost is therefore a non-issue for daily data on a single machine; the discipline buys reproducibility essentially for free. (Intraday, if enabled later, changes this materially and is scoped separately.)

---

## 15. How This Unblocks the Rest of the Platform

With the data layer specified, the dependency graph above it can proceed:

- **Feature Engine** can be designed against the Data Engine's point-in-time contract, inheriting lookahead-freedom for free.
- **Backtesting Engine** can rely on binding its simulated clock to the as-of knowledge time, getting research/production parity at the data boundary.
- **Experiment Manager** can record data-snapshot references, completing the reproducibility chain.
- **Strategy/Portfolio/Risk** remain blissfully market- and vendor-agnostic, because all Indian-market and provider specifics are sealed inside this layer.

The recommended next design document is **`03_BACKTESTING_ARCHITECTURE.md`**, which builds directly on the point-in-time serving path defined here.

---

*End of `docs/02_DATA_ARCHITECTURE.md`. This document governs the data layer and must remain consistent with `docs/00_PROJECT_SPEC.md` and `docs/01_SYSTEM_ARCHITECTURE.md`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their schemas, technologies, and algorithms from this design.*
