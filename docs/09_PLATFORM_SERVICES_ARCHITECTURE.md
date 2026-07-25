# Project Algroww — Platform Services Architecture

> **Document ID:** `docs/09_PLATFORM_SERVICES_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (cross-cutting foundation)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02`–`08`
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Core Infrastructure (composition root, clock, event bus, error taxonomy), Configuration, Logging, Monitoring, Database Layer

This document specifies the **cross-cutting foundation** — the five subsystems every other layer depends on but which depend on nothing above them. It answers one question: **what primitives does Algroww stand on, and how are they kept as shared mechanism rather than leaking policy into the basement?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no algorithms. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Exists (and Why It Is Only Mechanism)

Docs 02–08 describe the subsystems that *do* Algroww's work. Every one of them assumed a set of primitives already existed: something to wire dependencies together, an injectable clock, an event bus, typed errors, validated configuration, structured logging, operational health monitoring, and persistence behind contracts. This document defines those primitives.

The single governing principle for this layer, from `01_SYSTEM_ARCHITECTURE.md` §7: **the cross-cutting foundation provides primitives, never policy.** Configuration, Logging, System-Health Monitoring, Core Infrastructure, and the Database Layer are depended upon by everyone but contain **no research or trading decisions**. The reason is structural: foundation code is shared by all subsystems, so if policy (a risk rule, a strategy assumption, a cost model) leaked into the basement, unrelated subsystems would become coupled *through* the foundation — the worst kind of coupling because it is invisible from above. Keeping this layer to pure mechanism is what lets the subsystems above evolve independently.

A second principle: **dependencies point inward and this layer is the innermost.** The foundation depends on nothing above it. This is what makes it safe for everything to depend on it without creating cycles. It is precisely to preserve this that Monitoring is **split**: only *system-health* monitoring (pure operational observability) belongs here; *live-vs-expected surveillance* — which must read the knowledge base to compare against validated expectations — is a Research & Knowledge subsystem (doc 01 §4.19), not a foundation one. Putting surveillance here would have created an upward dependency from the basement; the split removes it.

---

## 2. Position in the Architecture

```
   ┌──────────────────────────────────────────────────────────────────┐
   │  ALL SUBSYSTEMS (docs 02–08)                                       │
   │  Data · Features · Strategy · Portfolio · Risk · Backtest ·        │
   │  Live Runtime · Execution · Broker · Research · Experiment ·       │
   │  Analytics                                                         │
   └───────────────────────────────┬──────────────────────────────────┘
                                    │ depend on (never the reverse)
                                    ▼
   ┌──────────────────────────────────────────────────────────────────┐
   │  CROSS-CUTTING FOUNDATION (this document)                          │
   │   Core Infrastructure · Configuration · Logging ·                  │
   │   System-Health Monitoring · Database Layer                        │
   │                                                                    │
   │   provides PRIMITIVES only — no research or trading policy          │
   │   (live-vs-expected surveillance is NOT here — see doc 01 §4.19)    │
   └────────────────────────────────────────────────────────────────  ┘
```

- **Everything depends on it; it depends on nothing above.** This is the innermost ring.
- **It provides mechanism, not decisions.** It defines *how* to wire, time, log, persist, and observe — never *what* to trade or *how much* risk to take.
- **It is where research/production parity is physically realized.** The composition root (Core Infrastructure) is what injects a simulated clock + historical data + simulated broker for backtest, or a wall clock + live data + real broker for live — using the identical core (docs 03/06). The parity promised everywhere above is *implemented* here.

---

## 3. Subsystem Boundaries Within This Layer

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Core Infrastructure** | Composition root / DI wiring; the clock abstraction; the event-bus contract; identifiers; shared value types; the error taxonomy. | Contain research/trading/vendor logic; read configuration files itself; depend on anything above. |
| **Configuration** | Single validated source of run parameters and secure secret references; typed config handed to the composition root. | Hold plaintext secrets; make runtime decisions; be fetched ad hoc by deep code. |
| **Logging** | Structured, leveled, correlated logging as a uniform capability. | Make control-flow decisions; be a data channel between modules; swallow errors. |
| **System-Health Monitoring** | Operational health/liveness checks; operational alerting; kill-switch *signaling* on operational failure. | Read the knowledge base or compare against validated expectations (that is surveillance, doc 01 §4.19); modify strategy/portfolio/execution logic; place/cancel orders; be a dependency of the core domain. |
| **Database Layer** | Persistence behind storage contracts for the distinct stores; data-version references; integrity. | Leak storage technology upward; contain business logic; mutate published historical facts in place. |

These five are the concrete membership of the "cross-cutting foundation" named in doc 01. Each is pure mechanism. (Live-vs-expected *surveillance* — the sibling of system-health monitoring — is intentionally *not* one of them; it lives in the Research & Knowledge ring because it reads the knowledge base, doc 01 §4.19.)

---

## 4. Core Infrastructure

### 4.1 Purpose
Provide the foundational primitives on which the entire architecture is assembled: the composition root that wires everything together, the injectable clock, the event bus, shared identifiers/value types, and the typed error taxonomy.

### 4.2 The composition root (where the whole system is wired)
The **composition root** is the single place where concrete implementations are constructed and injected into the ports that need them. It is the physical realization of dependency injection (doc 01 §8) and of mode-awareness (doc 01 §10): whether Algroww runs a backtest, paper, or live session is decided *here*, by wiring the appropriate adapters (simulated vs. live data provider; simulated vs. real broker; simulated vs. wall clock; Backtesting Engine vs. Live Runtime driver), and **no subsystem above branches on mode**. This is the mechanism that makes research/production parity real rather than aspirational.

**Startup sequence (the order matters).** Because every guarantee above ultimately rests on this wiring, the composition root follows a fixed, validated sequence:

1. **Load configuration** (doc §5) and **validate it fully** — invalid configuration fails fast here, before anything is constructed.
2. **Select mode** (backtest / paper / live) from the validated configuration — a data-driven selection, not a code branch.
3. **Resolve secrets** by reference (doc §5.4) for the selected mode (e.g., broker credentials for live); confirm they are present and, for live, fresh (e.g., Upstox token refresh, doc 06 §5.3).
4. **Construct the clock** — simulated (deterministic, seeded) for backtest; NTP-disciplined wall clock (§4.3) for paper/live.
5. **Construct the edge adapters** for the mode — data provider(s) and broker (simulated vs. real) — behind their ports.
6. **Construct the core** — Feature → Strategy → Portfolio → Risk — injecting the ports; the core is *identical* across modes and never sees which adapters it got.
7. **Construct the driver** — Backtesting Engine (simulated time) or Live Runtime (wall-clock time) — and the Execution Engine wired to the broker port.
8. **Wire cross-cutting services** — logging correlation context, event bus, system-health monitoring — and only then begin the run.

The invariant: **construction is total and validated before the first tick.** Nothing runs until the whole object graph is assembled and configuration/secrets/clock are confirmed. This ordering is what the AI-scaffolding role (doc 10) and future contributors rely on, and it is why mode is a wiring concern, never a branch buried in a subsystem.

### 4.3 The clock abstraction
Time is a **primitive, injected dependency** — never read ambiently. The clock abstraction lets the Backtesting Engine inject a deterministic simulated clock (doc 03) and the Live Runtime inject the wall clock (doc 01), using the same core. This is the linchpin of both determinism (research) and correct real-time behavior (live); it lives here because it is pure mechanism used by every temporal subsystem. **In live/paper mode the wall clock is sourced from an NTP-disciplined system clock, and the Live Runtime asserts sync freshness before ticking** — because fill-timestamp reconciliation and session-boundary correctness (docs 02/06) depend on an accurate clock, a stale or unsynced clock is a fail-safe halt rather than a silent proceed.

### 4.4 The event bus
Core Infrastructure owns the **event-bus contract** (doc 01 §6) — the mechanism by which reactive, decoupled consumers respond to occurrences (bar received, signal generated, order filled, risk breached) without producers knowing about them. It owns the *bus*, not the *events' meaning*: the semantics of a `RiskLimitBreached` event belong to the Risk Engine; the bus only guarantees delivery and, in backtest, deterministic ordering under the simulated clock (doc 03 §5–6).

### 4.5 The error taxonomy
Core Infrastructure defines the shared, typed **error taxonomy** (doc 01 §11): data errors, contract violations, risk rejections (as distinct from system errors), broker errors, and so on. Adapters translate vendor/broker-specific failures into this taxonomy at the boundary, so inner subsystems never see foreign error types. The taxonomy is mechanism; *what to do* about an error is each subsystem's policy.

### 4.6 What it must never do
- Contain research, trading, data-vendor, or broker logic.
- Read configuration files itself (it defines the wiring mechanism; Configuration owns the values and hands them in).
- Depend on any subsystem above it.

---

## 5. Configuration

### 5.1 Purpose
Be the single, explicit, version-controlled source of truth for all run parameters, validated once and injected — never fetched globally from deep code.

### 5.2 The configuration flow (doc 01 §12, made concrete)
```
   config/ (version-controlled values, secure secret references)
        │ loaded + validated once at startup
        ▼
   Configuration subsystem (typed, validated config object)
        │ handed to
        ▼
   Composition Root (Core Infrastructure)
        │ injects only the needed slice into each subsystem at construction
        ▼
   Subsystems receive already-valid configuration (least privilege)
```

### 5.3 Invariants
- **Single source of truth.** All run parameters — instrument universe, cost models, run mode, strategy parameters, rebalance cadence, environment, secret *references* — originate in `config/` and flow through this subsystem. Nothing load-bearing is hardcoded in subsystem internals.
- **Validate once, at the edge.** Configuration is parsed and validated at startup; invalid configuration fails fast *before* any run begins. Subsystems receive already-valid, typed configuration and need not re-validate.
- **Injected, not global.** Configuration is supplied at construction via the composition root; deep internal code never reaches out to a global config singleton (this preserves testability and reproducibility).
- **Versioned with results.** Every experiment records the exact configuration that produced it (docs 03/07), so a result is tied to its inputs.
- **Mode lives in configuration, not logic.** Backtest/paper/live is a configuration + wiring decision resolved at the composition root, never a branch inside a subsystem.

### 5.4 Secrets
Configuration holds **references** to secrets (broker/vendor credentials), never the secrets themselves. Secrets are supplied through secure external mechanisms and never committed to the repository (constitution security philosophy; docs 06/02). This keeps the repository safe to share and confines credential material to the secure boundary. **Short-lived credentials are refreshed, not hardcoded:** where a vendor issues expiring tokens (e.g., Upstox OAuth tokens expire daily, doc 06 §5.3), the secrets mechanism supports a scheduled pre-market refresh, and the Live Runtime confirms a valid, fresh credential before ticking — a failed refresh halts safely rather than proceeding unauthenticated.

### 5.5 What it must never do
- Hold plaintext secrets in the repository.
- Make runtime decisions (it supplies values; subsystems decide).
- Be read ad hoc by deep internal code (injected at construction only).

---

## 6. Logging

### 6.1 Purpose
Provide structured, contextual, leveled logging as a uniform capability across all subsystems, so behavior is observable and auditable — for research diagnosis and for capital-affecting audit.

### 6.2 Principles (doc 01 §13, made concrete)
- **Structured and correlated.** Logs are structured records carrying correlation context (run id, experiment id, strategy version) injected from the composition root, so a run's entire behavior can be reconstructed and tied to its ledger entry (doc 07).
- **Leveled and purposeful.** Levels distinguish routine progress from anomalies; capital-affecting and AI-initiated actions are logged in an auditable way (constitution security philosophy; doc 10).
- **Observation, not communication.** Subsystems never pass data to each other via logs. Logging has no influence on control flow. This is a hard boundary — logs are a *sink*, never a *channel*.
- **Feeds Monitoring.** The structured log/event stream is a primary input to Monitoring for liveness and live-vs-expected surveillance.
- **Never swallows errors.** Logging records errors; it never absorbs or hides them (the error still propagates per doc 01 §11).

### 6.3 What it must never do
- Make control-flow decisions.
- Be a data channel between modules.
- Swallow or hide errors.

---

## 7. System-Health Monitoring

### 7.1 Purpose
Continuously observe the **operational health and liveness** of the running platform and raise operational alerts. This is pure operational observability — the platform's early-warning system for *technical* failure, distinct from *strategy* decay.

### 7.2 What it watches (operational only)
- Are data feeds arriving (respecting the Bhavcopy lag and live-feed characteristics of doc 02)?
- Is the active pipeline driver (Backtesting Engine or Live Runtime) ticking?
- Are components responsive; are error rates spiking; is the process healthy?

Note what is **not** here: comparing a deployed strategy's live behavior against its *validated expectations* is **live-vs-expected surveillance**, a separate subsystem in the Research & Knowledge ring (doc 01 §4.19), because it must read the knowledge base. Keeping that concern out of the foundation is what preserves the "depends on nothing above" rule (§1). System-health monitoring and surveillance are siblings that share the *signal-only* discipline below but sit in different rings.

### 7.3 Monitoring signals; it does not act on capital
Consistent with the constitution's "fail safe," system-health monitoring can **signal** the kill-switch and raise alerts on operational failure, but it **never places or cancels orders itself**. The Risk Engine owns the kill-switch and its trip/reset semantics (doc 05 §5.5); the Execution Engine obeys the halt (doc 06 §11). Its power is to *observe and warn*, and to *trip the signal* — the acting is done by the risk/execution path. This separation ensures the component that watches is not also the component that trades. (The same signal-only discipline applies to surveillance in doc 01 §4.19.)

### 7.4 What it must never do
- Read the knowledge base or compare against validated expectations (that is surveillance, doc 01 §4.19).
- Modify strategy, portfolio, or execution logic.
- Place or cancel orders (it signals; risk/execution act).
- Be a dependency of the core domain logic (the core must run without it; it observes from outside).

### 7.5 Operator interface surface (acknowledged, deferred)
Algroww is single-operator, so its human-facing surface is intentionally minimal — but it must exist, and it is named here so the first Phase 0 contributor does not invent one ad hoc. The operator interacts with Algroww to: launch runs, register hypotheses and review proposals, inspect experiments/knowledge-base queries and Analytics reports (doc 11), **approve capital-affecting promotion gates and kill-switch resets** (docs 05/08), and receive alerts. The concrete form — CLI, notebook widgets, dashboards, and alert delivery channel(s) (e.g., email/Telegram/Slack) — is **deliberately deferred to build-phase tooling**; only two things are fixed by architecture: (a) alert *delivery* is an operational concern of this foundation layer (adjacent to Monitoring), and (b) the interface may **never** grant a capability that bypasses the guardrails — in particular, capital approvals remain explicit human actions (doc 08 §7.2) regardless of how they are surfaced.

---

## 8. Database Layer

### 8.1 Purpose
Provide persistence behind storage contracts for the distinct stores Algroww needs, so that storage technology is swappable and never leaks into the domain.

### 8.2 The distinct stores (different access patterns, one discipline)
The platform has several stores with genuinely different access patterns, each behind its own contract (docs 02/07):

- **Market-data store** — the four-artifact, bitemporal, append-only time-series (Raw OHLCV, Corporate Actions, Adjustment Factors, derived Adjusted OHLCV) of doc 02, optimized for broad-universe / long-history reads.
- **Experiment ledger** — the immutable, append-only run records with full provenance (doc 07).
- **Knowledge base** — the curated, queryable, relationship-rich store of hypotheses, results, observations, and failures (doc 07).
- **Model-artifact store** — versioned trained ML model binaries/artifacts (doc 04 §7). These do not fit the time-series, ledger, or knowledge-base access patterns, so they are a distinct store: content-addressed/versioned artifacts, **referenced by** (not embedded in) the experiment ledger's run records, so that a run reproducibly names the exact trained model it used (doc 07 §5) without bloating the ledger. This is the single home for trained-model storage; docs 04 (§12) and 08 reference it rather than redefining it.

Each may use different physical technology chosen against its access pattern (doc 00 tech-stack rationale), but **all sit behind storage interfaces** so the choice is swappable and invisible above.

### 8.3 Invariants
- **Technology never leaks upward.** No subsystem above knows whether a store is files, a time-series DB, or a relational/graph store.
- **No business logic.** The Database Layer persists and retrieves; it never computes features, signals, risk, or metrics.
- **Append-only where history matters.** Market data and the ledger are append-only; corrections create new knowledge-time versions rather than overwriting (docs 02/07), preserving reproducibility.
- **Versioned references.** The layer exposes the versioned snapshot/record references that the Experiment Manager and Data Engine rely on for reproducibility.

### 8.4 What it must never do
- Leak storage technology into the domain.
- Contain business logic.
- Mutate published historical facts in place.

---

## 9. How the Foundation Realizes Platform-Wide Guarantees

This layer is where several promises made throughout docs 02–08 are *physically implemented* rather than merely asserted:

- **Research/production parity** — realized by the composition root wiring the same core to different injected edges (§4.2).
- **Determinism** — realized by the injected clock, seeded/injected randomness, and the event bus's deterministic ordering under the simulated clock (§4.3–4.4; doc 03).
- **Reproducibility** — realized by Configuration versioning (§5.3), the Database Layer's versioned/append-only stores (§8.3), and correlated logging (§6.2), which together let the Experiment Manager (doc 07) capture and regenerate any result.
- **Broker/vendor independence** — realized by the composition root injecting adapters behind ports and the error taxonomy translating foreign failures at the boundary (§4.2, §4.5).
- **Fail-loud / fail-safe** — realized by the shared error taxonomy (§4.5), logging that never swallows (§6.2), and Monitoring's signal-only kill-switch path (§7.3).
- **Least-privilege security** — realized by Configuration injecting only the needed slice and holding only secret references (§5.3–5.4).

In other words: the foundation is small, but the platform's most important cross-cutting guarantees *live and die here*. A defect in this layer is a defect everywhere.

---

## 10. Error Handling

- **The taxonomy is defined here; the responses live above.** Core Infrastructure owns the typed error taxonomy (§4.5); each subsystem decides how to respond (halt the backtest, reject the target, trip the kill-switch) per doc 01 §11.
- **Configuration fails fast.** Invalid configuration halts startup before any run begins (§5.3) — fail loud, before capital or compute is spent.
- **Foundation errors are surfaced, never hidden.** Logging records but never swallows; Monitoring alerts. The foundation makes errors *observable*; it does not decide their consequences.
- **Storage integrity errors are fatal.** A detected violation of append-only/versioning invariants (§8.3) is treated as a top-severity fault, because it threatens reproducibility itself.

---

## 11. Testing Strategy for the Foundation

- **Composition-root wiring tests.** Assert that swapping mode (backtest/paper/live) is purely a wiring change and that no subsystem branches on mode; the same core accepts either set of injected edges.
- **Clock-injection tests.** Assert no component reads wall-clock time directly; a deterministic clock yields deterministic behavior (with doc 03).
- **Event-bus determinism tests.** Assert deterministic ordering under the simulated clock; delivery guarantees hold.
- **Error-taxonomy translation tests.** Assert adapters translate foreign errors into the taxonomy so inner subsystems never see vendor/broker error types.
- **Configuration validation tests.** Assert invalid configuration fails fast at startup; secrets are references only; config is injected, not globally fetched.
- **Logging-boundary tests.** Assert logs never influence control flow and never carry inter-module data; errors are never swallowed.
- **Monitoring-boundary tests.** Assert Monitoring can signal the kill-switch but cannot place/cancel orders and is not a core-domain dependency.
- **Storage-contract tests.** Assert technology does not leak upward; append-only/versioning invariants hold; versioned references reconstruct exact views (with docs 02/07).

These encode the foundation's defining property — pure mechanism with strict boundaries — as failing builds.

---

## 12. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **The foundation is mechanism, never policy**; it is the innermost ring and depends on nothing above.
- **Core Infrastructure owns the composition root, injectable clock, event bus, and error taxonomy** — the physical basis of DI, mode-awareness, determinism, and parity.
- **Configuration is a single validated source, injected not global, secrets-by-reference, versioned with results.**
- **Logging is structured/correlated observation only** — never a channel, never swallows errors.
- **System-Health Monitoring observes and signals** operational health but never trades; *live-vs-expected surveillance* is a separate Research-ring subsystem (doc 01 §4.19) that feeds decay detection (doc 08).
- **The Database Layer hides storage technology behind contracts** for the market-data, ledger, knowledge-base, and model-artifact stores, with append-only/versioned integrity.

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **Configuration layering** (environment overlays, how `config/` is structured) and the secret-management mechanism used. *Resolved (Phase 0): the on-disk file format is TOML, parsed by the standard-library `tomllib` (no third-party dependency, typed scalars/datetimes, consistent with `pyproject.toml`); `TomlConfigLoader` is a thin edge adapter that produces the mapping `MappingConfigLoader` validates, so no validation is duplicated per format. Environment overlays remain deferred.*
2. **Logging sink(s) and structured format** concrete choices, and log retention.
3. **Monitoring alerting channels and health-check specifics** (what is checked, how alerts reach a single operator).
4. **Concrete storage technologies** per store (columnar files / time-series DB / relational / graph / artifact store), chosen against access patterns — shared with docs 02/07 open items.
5. **DI mechanism** (framework vs. hand-wired composition root) suited to single-operator maintainability.
6. **Operator interface form** (§7.5) — CLI vs. notebook vs. dashboard, and alert-delivery channel(s) — deferred to build-phase tooling, bounded by the no-guardrail-bypass rule.

---

## 13. How This Completes the Foundation

With the platform-services layer specified, every subsystem above (docs 02–08) now rests on an explicitly-defined foundation rather than assumed primitives. The cross-cutting guarantees the whole platform depends on — parity, determinism, reproducibility, broker/vendor independence, fail-loud/fail-safe, least privilege — are shown to be *implemented here*, in pure mechanism, with strict boundaries that keep policy out of the basement.

The remaining design documents — **`10_AI_INTEGRATION_ARCHITECTURE.md`** (the bounded AI research-collaborator surface) and **`11_ANALYTICS_ARCHITECTURE.md`** (versioned metrics over immutable substrate) — complete the set, after which the design phase is complete and Phase 0 implementation can begin.

---

*End of `docs/09_PLATFORM_SERVICES_ARCHITECTURE.md`. This document governs the cross-cutting foundation and must remain consistent with `docs/00`–`08`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their formats, technologies, and mechanisms from this design.*
