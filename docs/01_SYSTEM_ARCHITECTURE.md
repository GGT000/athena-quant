# Project Algroww — System Architecture

> **Document ID:** `docs/01_SYSTEM_ARCHITECTURE.md`
> **Status:** Authoritative architectural blueprint
> **Parent document:** `docs/00_PROJECT_SPEC.md` (constitutional)
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Referenced by:** Every subsystem design document and implementation phase

This document answers a single question: **how is Algroww organized internally?** It defines the subsystems, their responsibilities and boundaries, the dependency rules that hold them apart, and the flows of data, events, configuration, logs, and errors that connect them. It derives its authority from, and must remain consistent with, the constitutional specification in `00_PROJECT_SPEC.md`.

This is an *architecture* document. It deliberately contains **no implementation code, no class designs, and no algorithms**. It describes structure, contracts, ownership, and flow. Concrete schemas, interface signatures, and algorithms belong to later phase documents that descend from this blueprint.

---

## 1. Architectural Overview

Algroww is structured as a set of **independent subsystems communicating across stable interfaces**, organized into concentric rings of dependency. The innermost rings hold slow-changing, abstract concepts (what a strategy is, what risk means, how a backtest works); the outermost rings hold volatile, concrete details (a specific broker's API, a particular data vendor's format, a storage technology). **Dependencies always point inward.** No inner subsystem may know anything about an outer one.

This is a direct application of the clean-architecture principle from the constitution. The valuable, durable core of Algroww — the research logic — must be insulated from the churn of the outside world so that swapping Upstox for another broker, or one data vendor for another, never reaches into research code. The mechanism that makes this real is **interface-driven design with dependency injection**: every replaceable capability is defined first as an abstract contract, and concrete implementations are supplied from the outside.

Three structural ideas govern the whole architecture:

- **Subsystems own responsibilities, not each other.** Each subsystem has one clearly bounded responsibility and exposes a contract. It is the sole owner of its concern and is forbidden from reaching into the internals of any other subsystem.
- **The same core runs research and live trading.** Because data and execution arrive through injected ports, the identical strategy/portfolio/risk core is wired to historical data and a simulated broker for backtesting, and to live data and a real broker for production. This guarantees research/production parity — the single most important property for trustworthy research.
- **Research is the center of gravity; execution is a leaf.** The architecture invests the most structural care in the research, backtesting, and knowledge subsystems. Execution and the broker layer are deliberately thin, isolated, and replaceable.

Algroww is designed to support, from day one and without redesign: multiple brokers, multiple data providers, multiple exchanges, multiple strategies, multiple portfolio-construction methods, multiple feature libraries, multiple machine-learning models, and multiple execution modes (backtest, paper, live). Nowhere does the architecture assume singularity of any of these.

---

## 2. High-Level System Diagram

The following diagram shows the dependency rings and the principal subsystems. Arrows in the dependency model point **inward** (outer depends on inner); data and events flow in both directions across the interfaces, as detailed in later sections.

```
        ┌──────────────────────────────────────────────────────────────────────┐
        │                       RESEARCH & KNOWLEDGE RING                        │
        │                                                                        │
        │   ┌───────────────┐   ┌────────────────┐   ┌────────────────────────┐  │
        │   │ Research      │   │ Experiment     │   │ Analytics              │  │
        │   │ Engine        │   │ Manager        │   │ (performance, reports) │  │
        │   └───────┬───────┘   └────────┬───────┘   └───────────┬────────────┘  │
        │   ┌───────────────┐   ┌────────────────────────┐                        │
        │   │ Surveillance  │   │ AI Integration Surface │ (bounded collaborator) │
        │   │ (live-vs-exp) │   │                        │                        │
        │   └───────────────┘   └────────────────────────┘                        │
        │           │ orchestrates       │ records               │ analyzes      │
        └───────────┼────────────────────┼───────────────────────┼──────────────┘
                    │                    │                       │
        ┌───────────┼────────────────────┼───────────────────────┼──────────────┐
        │           ▼      CORE DOMAIN RING (abstract, stable)    ▼              │
        │   ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌────────────┐  │
        │   │ Feature      │  │ Strategy     │  │ Portfolio    │  │ Risk       │  │
        │   │ Engine       │─▶│ Engine       │─▶│ Engine       │─▶│ Engine     │  │
        │   └──────┬───────┘  └──────────────┘  └──────────────┘  └─────┬──────┘  │
        │          │                                                    │         │
        │   ┌──────┴───────┐  ┌──────────────┐            ┌─────────────┴──────┐  │
        │   │ Backtesting  │  │ Live Runtime │  drivers:  │ Execution Engine   │  │
        │   │ Engine (sim  │  │ (wall clock, │  sim vs.   │ (mode-aware)       │  │
        │   │ clock+broker)│  │ paper/live)  │  real time │                    │  │
        │   └──────────────┘  └──────────────┘            └─────────┬──────────┘  │
        └─────────────────────────────────────────────────────────┼─────────────┘
                    │ port                                          │ port
        ┌───────────┴──────────────┐                  ┌────────────┴─────────────┐
        │     DATA ACCESS RING      │                  │     EXECUTION RING        │
        │  ┌────────────────────┐   │                  │   ┌───────────────────┐   │
        │  │ Data Engine        │   │                  │   │ Broker Layer       │   │
        │  │ (provider-agnostic)│   │                  │   │ (broker-agnostic)  │   │
        │  └─────────┬──────────┘   │                  │   └─────────┬─────────┘   │
        │  ┌─────────┴──────────┐   │                  │   ┌─────────┴─────────┐   │
        │  │ Data Providers      │  │                  │   │ Brokers           │   │
        │  │ (vendor adapters)   │  │                  │   │ (Upstox, sim, …)  │   │
        │  └────────────────────┘   │                  │   └───────────────────┘   │
        └───────────────────────────┘                  └───────────────────────────┘

        ┌──────────────────────────────────────────────────────────────────────┐
        │                 CROSS-CUTTING FOUNDATION (used by all)                 │
        │   Core Infrastructure · Configuration · Logging · Database Layer ·     │
        │   System-Health Monitoring                                            │
        └──────────────────────────────────────────────────────────────────────┘
```

The **cross-cutting foundation** (infrastructure, configuration, logging, database, system-health monitoring) is depended upon by every ring but depends on nothing above it. It provides primitives — not policy — so it never encodes research or trading logic. (Note: *live-vs-expected surveillance* — comparing a deployed strategy's behavior against its validated expectations — is a distinct concern that lives in the Research & Knowledge ring, not the foundation, because it reads knowledge; see §4.5 and §4.19.)

---

## 3. Core Subsystems

Algroww is composed of the following subsystems. Each is defined fully in Section 4. They are grouped by ring:

**Cross-cutting foundation**
1. Core Infrastructure
2. Configuration
3. Logging
4. Database Layer
5. System-Health Monitoring

**Data access ring**
6. Data Engine
7. Data Providers

**Core domain ring**
8. Feature Engine
9. Strategy Engine
10. Portfolio Engine
11. Risk Engine
12. Backtesting Engine
13. Live Runtime (Live Engine)
14. Execution Engine

**Execution ring**
15. Broker Layer

**Research & knowledge ring**
16. Research Engine
17. Experiment Manager
18. Analytics
19. Live-vs-Expected Surveillance
20. AI Integration Surface

Each subsystem is described below in terms of three things: its **purpose**, what it **owns** (its exclusive responsibility), and what it must **never** do (the boundary that keeps the architecture clean). The "never" clauses are as important as the responsibilities — they are the enforceable expression of separation of concerns.

---

## 4. Responsibilities of Each Subsystem

### 4.1 Core Infrastructure
**Purpose.** Provide the foundational primitives every other subsystem relies on: the dependency-injection wiring/composition mechanism, the abstract clock abstraction (so time is injectable and research is deterministic), identifiers, common value types, the event-bus contract, and shared error types.
**Owns.** The composition root and DI container conventions; the clock abstraction; the event-bus interface; foundational shared types and error taxonomy.
**Never.** Never contains research, trading, data-vendor, or broker logic. Never reads configuration files directly (it defines the mechanism; Configuration owns the values). Never depends on any subsystem above it.

### 4.2 Configuration
**Purpose.** Be the single, explicit, version-controlled source of truth for all run parameters: instrument universes, cost models, run modes, strategy parameters, environment selection, and secure references to credentials.
**Owns.** Parsing, validating, and exposing typed configuration to the composition root, which injects it where needed. Ownership of *where* configuration comes from and *how* it is validated.
**Never.** Never holds secrets in plaintext in the repository (it references secrets via secure mechanisms). Never makes runtime decisions itself — it supplies values; subsystems decide. Never is read ad hoc by deep internal code; configuration is injected at construction, not fetched globally.

### 4.3 Logging
**Purpose.** Provide structured, contextual, leveled logging as a uniform capability across all subsystems, so behavior is observable and auditable.
**Owns.** The logging contract and structured-log format; correlation of logs to runs/experiments via injected context.
**Never.** Never makes control-flow decisions. Never is the channel for inter-module communication (logs are for observation, not for passing data between subsystems). Never silently swallows errors.

### 4.4 Database Layer
**Purpose.** Provide persistence behind storage interfaces for the distinct stores Algroww needs: time-series market data, the experiment ledger, and the knowledge base. Each store has different access patterns and may use different technology, but all sit behind contracts.
**Owns.** Storage contracts and the mapping from domain concepts to physical storage; data-versioning references; transactional integrity of persisted artifacts.
**Never.** Never leaks storage technology into the domain (no subsystem above knows whether something is a file, a time-series DB, or a relational store). Never contains business logic — it persists and retrieves; it does not compute features, signals, or risk.

### 4.5 System-Health Monitoring
**Purpose.** Continuously observe the operational health and liveness of the running platform — are data feeds arriving, is the active pipeline driver ticking, are components responsive, are errors spiking? This is pure operational observability and belongs in the foundation.
**Owns.** Health checks, liveness/responsiveness monitoring, operational alerting, and kill-switch *signaling* on operational failure.
**Never.** Never modifies strategy, portfolio, or execution logic. Never places or cancels orders itself (it can *signal* a halt; the Execution/Risk layers act on it). Never is a dependency of the core domain logic. Never reads the knowledge base — *live-vs-expected surveillance* (which does) is a separate subsystem in the Research & Knowledge ring (§4.19), so the foundation's "depends on nothing above" rule is preserved.

### 4.6 Data Engine
**Purpose.** Present a single, provider-agnostic, point-in-time interface to all market data, fundamentals, instrument metadata, and corporate actions. It is the port through which the core domain obtains data, regardless of which vendor supplied it.
**Owns.** The canonical instrument master (including delisted instruments to defeat survivorship bias), corporate-action handling and adjusted/unadjusted series construction, trading-calendar and exchange/segment semantics, and reconciliation across multiple providers. Guarantees point-in-time access semantics ("what was knowable at time *t*").
**Never.** Never exposes vendor-specific quirks upward (those are confined to Data Providers). Never returns data that leaks the future. Never computes features or indicators (that is the Feature Engine's job). Never knows about strategies, portfolios, or execution.

### 4.7 Data Providers
**Purpose.** Adapt specific external data vendors to the Data Engine's contracts. Each provider is an interchangeable adapter.
**Owns.** All vendor-specific knowledge: authentication, request shapes, rate limits, format translation into Algroww's canonical types.
**Never.** Never is referenced directly by any core-domain subsystem — only the Data Engine consumes providers. Never imposes its native format on the rest of the system. Never makes assumptions that only one provider exists.

### 4.8 Feature Engine
**Purpose.** Compute features and indicators from data obtained through the Data Engine, under strict point-in-time discipline. Supports multiple, pluggable feature libraries.
**Owns.** The feature/indicator contract; the guarantee that every feature is computed using only information available at its timestamp; the registry of available features.
**Never.** Never fetches data directly from providers (it consumes the Data Engine). Never makes trading decisions (it produces inputs, not signals). Never persists or interprets results — it computes and returns.

### 4.9 Strategy Engine
**Purpose.** Host strategies — each a hypothesis that consumes features/data and a clock and emits signals or target positions. Supports an arbitrary number of independent, coexisting strategies and multiple machine-learning models behind a model contract.
**Owns.** The strategy contract; the lifecycle of a strategy *as code* (versioned, testable in isolation); the registry of strategies.
**Never.** **Never communicates with the broker or the Execution Engine directly.** Never constructs portfolios or sizes positions across strategies (that is the Portfolio Engine). Never validates risk (that is the Risk Engine). Never fetches raw data or computes its own indicators outside the Feature Engine's contract. A strategy emits intent; it does not act.

### 4.10 Portfolio Engine
**Purpose.** Combine signals/target positions from one or many strategies into a single coherent target portfolio, subject to constraints, using pluggable portfolio-construction and optimization methods. Owns capital allocation across strategies.
**Owns.** The portfolio-construction contract; aggregation and allocation logic across multiple strategies; multiple interchangeable optimizers.
**Never.** **Never calculates indicators or features.** Never evaluates strategy logic (it consumes strategy *outputs*). Never places orders. Never performs final risk validation (it proposes a target; Risk validates it).

### 4.11 Risk Engine
**Purpose.** Define and enforce risk policy — exposure limits, drawdown controls, position-sizing rules, kill-switch conditions — as an independent gatekeeper that validates target portfolios before they can become orders, in both research and live modes.
**Owns.** The risk-rule contract and the authoritative risk verdict; gating at every promotion and every execution decision.
**Never.** Never depends on strategy internals or portfolio-construction internals — it validates their *outputs* against policy. Never places orders. Never is bypassed: nothing reaches execution without passing Risk. Its independence is deliberate so that risk policy cannot be quietly weakened by changes elsewhere.

### 4.12 Backtesting Engine
**Purpose.** Replay historical data deterministically through the *same* Feature → Strategy → Portfolio → Risk core, using a simulated clock and a simulated broker, with realistic Indian-market cost/slippage/lot-size modeling and guaranteed absence of lookahead. This is the heart of the research layer.
**Owns.** The simulation clock and event sequencing; realistic fill/cost simulation via the simulated broker adapter; the invariants that matter most — no lookahead, no survivorship leakage, cash/position conservation, correct corporate-action handling.
**Never.** Never contains strategy or portfolio logic of its own (it *drives* the real core; it does not reimplement it). Never reaches the live broker. Never relies on wall-clock time or nondeterministic ordering.

### 4.13 Live Runtime (Live Engine)
**Purpose.** Drive the core pipeline in paper and live modes — the production counterpart of the Backtesting Engine. Where the Backtesting Engine advances a *simulated* clock over history, the Live Runtime advances *real* (wall-clock) time, dispatches events as live data arrives, invokes the Feature → Strategy → Portfolio → Risk pipeline on the configured rebalance/invocation cadence, and hands approved targets to the Execution Engine. It is the missing mirror of the Backtesting Engine: both are *pipeline drivers*, one over simulated time and one over real time, driving the identical core.
**Owns.** The live event loop and wall-clock ticking; scheduling of strategy invocation/rebalance in production; dispatch of live market-data events into the pipeline; the run lifecycle in paper/live mode.
**Never.** Never contains strategy, portfolio, or risk logic (it *drives* the same core the Backtesting Engine drives; it never reimplements it). Never places orders itself (it invokes the pipeline and passes approved targets to the Execution Engine, which sequences order lifecycle). Never bypasses the Risk Engine. Never runs backtests (the Backtesting Engine owns simulated time).

### 4.14 Execution Engine
**Purpose.** Translate a risk-approved target portfolio into concrete orders and manage their lifecycle, in a mode-aware way (backtest → simulated broker; paper → paper broker; live → real broker). It is the bridge from intent to action.
**Owns.** Order generation from approved targets, order lifecycle management (placement, modification, cancellation, fills), and reconciliation of intended vs. actual positions — all expressed against the Broker Layer's abstract contract.
**Never.** **Never knows strategy logic** — it acts on approved targets and has no idea why a target was chosen. Never computes features, signals, or risk. Never talks to a specific broker's API directly (only through the Broker Layer). Never executes a target that has not passed the Risk Engine.

### 4.15 Broker Layer
**Purpose.** Provide a broker-agnostic contract for order routing and account/position state, with interchangeable adapters (Upstox first; a simulated broker mirroring the same contract for backtest/paper; future brokers later).
**Owns.** All broker-specific knowledge: authentication, order semantics, account/position retrieval, error translation into Algroww's taxonomy.
**Never.** Never is referenced directly by the core domain except through the Execution Engine. Never makes trading decisions. Never assumes a single broker exists. Vendor quirks stop here.

### 4.16 Research Engine
**Purpose.** Orchestrate the scientific research lifecycle (idea → hypothesis → features → historical validation → walk-forward → paper → small capital → production → monitoring → knowledge base), enforcing that each gated transition meets its criteria.
**Owns.** The research lifecycle state machine; orchestration of validation runs (historical, walk-forward, out-of-sample, multiple-testing accounting); the promotion gates.
**Never.** Never reimplements feature/strategy/portfolio/risk logic (it orchestrates them). Never places live orders directly — it promotes strategies through gates; Execution acts. Never bypasses the Risk Engine or the Experiment Manager.

### 4.17 Experiment Manager
**Purpose.** Record every experiment — backtest, validation run, parameter sweep — with its full reproducible context (data version, code version, configuration, seeds, results) so that nothing is ever un-reproducible or forgotten, and feed durable findings into the knowledge base.
**Owns.** The experiment ledger and its immutable records; the linkage of each result to the exact inputs that produced it; the queryable knowledge base of hypotheses, results, observations, failures, and deployed strategies.
**Never.** Never alters experiment records after the fact (the ledger is append-only/immutable). Never runs experiments itself (the Research/Backtesting engines run; it records). Never contains domain computation.

### 4.18 Analytics
**Purpose.** Compute performance, risk, and attribution analytics over experiment results and live trading, and produce comparable reports across experiments and strategies. Fully specified in `11_ANALYTICS_ARCHITECTURE.md`.
**Owns.** Performance and risk metric computation (including tax-aware and holding-duration-aware total-return metrics, per docs 02/03), cross-experiment comparison, and reporting outputs. Metric definitions are versioned so comparisons remain meaningful as metrics evolve.
**Never.** Never makes trading or promotion decisions (it informs them). Never mutates the experiment ledger. Never fetches raw market data directly outside the Data Engine.

### 4.19 Live-vs-Expected Surveillance
**Purpose.** Continuously compare a deployed strategy's *live* behavior against the *validated expectations* recorded for it (doc 07), and surface persistent, meaningful divergence as the decay signal the Research Engine consumes (doc 08 §8). Unlike system-health monitoring (§4.5), this is a *research* concern — it reads the knowledge base — so it lives in the Research & Knowledge ring, not the foundation.
**Owns.** The comparison of live results against validated expectations; divergence/decay signaling to the Research Engine; surveillance alerting and kill-switch *signaling* on strategy misbehavior.
**Never.** Modifies strategy/portfolio/execution logic. Places or cancels orders (it signals; risk/execution act). Alters the ledger or knowledge base. Makes the promotion/demotion decision itself (it feeds the Research Engine, which decides).

### 4.20 AI Integration Surface
**Purpose.** Provide the bounded, interface-mediated, auditable roles through which AI assistants participate in research — proposing hypotheses, scaffolding feature/strategy/model implementations against contracts, analyzing and explaining results, flagging self-deception risks, and querying the knowledge base as memory (fully specified in doc 10).
**Owns.** The mediated surface for AI participation; provenance tagging of AI-originated hypotheses/annotations/code; routing of AI proposals into the same lifecycle as human ones.
**Never.** Holds capital authority of any kind — never approves a promotion gate, never places/modifies/cancels orders, never relaxes risk, never resets the kill-switch. Never mutates the ledger (it proposes and annotates only). Never is a dependency of core-domain correctness or safety (it is an amplifier, not a dependency).

---

## 5. Data Flow Through the Platform

Information moves through Algroww along a single, consistent pipeline. The same pipeline serves both research and live trading — only the data source (historical vs. live) and the execution target (simulated vs. real broker) differ, because both are injected ports.

```
        Market Data (via Data Engine, point-in-time)
                        │
                        ▼
        Feature / Indicator Generation (Feature Engine)
                        │
                        ▼
        Strategy Evaluation → signals / target positions (Strategy Engine)
                        │
                        ▼
        Portfolio Construction → target portfolio (Portfolio Engine)
                        │
                        ▼
        Risk Validation → approved / rejected target (Risk Engine)
                        │
                        ▼
        Execution → orders (Execution Engine → Broker Layer)
                        │
                        ▼
        Performance Tracking (Analytics)
                        │
                        ▼
        Experiment Storage (Experiment Manager → Database Layer)
                        │
                        ▼
        Knowledge Base (permanent, queryable)
```

Key properties of this flow:

- **It is strictly one-directional in research mode.** Data never flows backward; downstream stages never reach back to mutate upstream ones. This is what makes the pipeline reproducible and lookahead-free.
- **Risk sits between intent and action.** No target becomes orders without passing the Risk Engine. This placement is deliberate and non-negotiable.
- **The tail of the pipeline is knowledge.** Every run terminates in durable, queryable storage. Research compounds because the pipeline always ends by recording.
- **In backtest mode**, the Backtesting Engine drives this exact pipeline under a simulated clock, feeding historical data in and routing orders to the simulated broker. In **live mode**, the Live Runtime (§4.13) drives it under the wall clock with live data and the real broker, handing risk-approved targets to the Execution Engine. The middle of the pipeline is identical in both.

---

## 6. Event Flow

Where components must *react* to occurrences rather than be called in a fixed chain, they communicate through a well-defined **event bus** (whose contract is owned by Core Infrastructure). This complements — it does not replace — the directed data pipeline of Section 5. Direct, synchronous calls remain correct for tight, deterministic logic; events are used where decoupling producers from reactive consumers adds value.

Representative events and their reactive consumers:

```
  BarReceived / TickReceived ──▶ Feature Engine (compute), Monitoring (liveness)
  FeaturesComputed           ──▶ Strategy Engine
  SignalGenerated            ──▶ Portfolio Engine, Logging, Experiment Manager
  TargetPortfolioProposed    ──▶ Risk Engine
  RiskApproved / RiskRejected──▶ Execution Engine, Logging, Monitoring
  OrderPlaced / OrderFilled  ──▶ Analytics, Monitoring, Experiment Manager
  RiskLimitBreached          ──▶ Execution Engine (halt), Monitoring (alert)
  ExperimentCompleted        ──▶ Analytics, Experiment Manager, Research Engine
  StrategyPromoted / Demoted ──▶ Research Engine, Monitoring, Logging
```

Why event-driven *where appropriate*:

- **New reactive consumers can be added without modifying producers.** A new monitor, a second risk check, or an additional logger subscribes to existing events; no upstream code changes. This is the open-for-extension property the constitution requires.
- **It mirrors the temporal reality of markets.** Bars arrive, signals fire, orders fill — these are naturally events.
- **Determinism is preserved in research.** In backtest mode the event bus is driven by the simulated clock with deterministic ordering, so event-driven flow does not compromise reproducibility. Events are an organizing principle, not a source of nondeterminism.

The qualifier matters: indirection has a cost in legibility, so events are used deliberately at subsystem seams, not pervasively inside a subsystem's own logic.

---

## 7. Dependency Rules

These rules are the enforceable expression of separation of concerns. Each is stated with its rationale, because a rule without a reason cannot be applied to new cases.

1. **Dependencies point inward only.** Outer rings (data access, execution, foundation adapters) may depend on inner contracts; inner rings (core domain, research) must never depend on outer implementations. *Why:* it insulates the durable research core from volatile external detail, so vendor/broker churn never reaches research logic.

2. **The Strategy Engine must never communicate directly with the Broker Layer or Execution Engine.** A strategy emits intent (signals/targets) and stops. *Why:* coupling strategy to execution would destroy research/production parity, make strategies untestable in isolation, and entangle "what to do" with "how to act."

3. **The Execution Engine must never know strategy logic.** It acts on a risk-approved target and has no knowledge of why it was chosen. *Why:* execution must be a thin, robust, broker-agnostic bridge; embedding strategy logic would make it un-reusable across strategies and impossible to reason about safely.

4. **The Portfolio Engine must never compute indicators or features.** It consumes strategy outputs and produces target portfolios. *Why:* mixing feature computation into portfolio logic violates single responsibility and creates two sources of truth for features, inviting lookahead and inconsistency.

5. **The Risk Engine is independent and unbypassable.** Nothing reaches execution without Risk's approval, and Risk depends on no subsystem's internals. *Why:* risk is the last line of defense for capital; if it depended on or could be bypassed by other subsystems, a change elsewhere could silently weaken it.

6. **Data Providers and Brokers are interchangeable adapters, referenced only through their ports.** No core subsystem imports a specific provider or broker. *Why:* this is what makes "multiple data providers / multiple brokers" real rather than aspirational; it confines vendor knowledge to one replaceable place.

7. **The Feature Engine consumes data only through the Data Engine.** It never touches providers directly. *Why:* point-in-time and corporate-action correctness live in the Data Engine; bypassing it would reintroduce lookahead and survivorship bugs.

8. **The cross-cutting foundation provides primitives, never policy.** Configuration, Logging, Database, Infrastructure, and System-Health Monitoring are depended upon by everyone but contain no research or trading decisions. *Why:* foundation code is shared by all; embedding policy there would couple unrelated subsystems through the basement. (Live-vs-expected surveillance, which reads the knowledge base, is deliberately *not* in the foundation — it is a Research & Knowledge subsystem, §4.19 — so the foundation truly depends on nothing above.)

9. **No subsystem depends on another subsystem's internals — only on its published contract.** *Why:* contracts are the stable seams that allow each subsystem to evolve independently and to be tested with fakes.

10. **No subsystem assumes singularity.** Never assume one strategy, one broker, one provider, one exchange, or one portfolio method. *Why:* the platform must absorb years of additions without rewrite; singularity assumptions are the seeds of future rewrites.

11. **The Backtesting Engine and Live Runtime are peers — pipeline drivers, not pipeline logic.** One drives the core over simulated time (deterministic, historical); the other drives the identical core over wall-clock time (paper/live). Neither reimplements the Feature/Strategy/Portfolio/Risk core, and neither places orders itself (the Execution Engine does). *Why:* this symmetry is what makes research/production parity real — the same core is exercised by both drivers, so a strategy cannot behave differently live except through the deliberately-injected edges (data source, clock, broker).

---

## 8. Interface Philosophy

Interfaces are the load-bearing elements of this architecture. They are designed to outlast their implementations.

- **Contract before implementation.** Every replaceable capability — data provider, broker, strategy, feature library, ML model, portfolio optimizer, risk rule, storage backend — is defined first as an abstract contract. Implementations depend on the contract, never on each other.
- **Ports and adapters.** Inner subsystems define *ports* (the interfaces they need); outer subsystems supply *adapters* (the implementations). The Data Engine and Broker Layer are the canonical ports; vendor providers and broker adapters are the canonical adapters.
- **Interfaces express intent, not mechanism.** A contract states *what* is guaranteed (e.g., point-in-time data access, an order lifecycle, a risk verdict), never *how* it is achieved. This keeps the contract stable while implementations vary.
- **Contracts are versioned.** Breaking a contract is a deliberate, visible event so that adapters and dependents evolve safely.
- **Contracts are test seams.** Every contract has shared contract tests that all implementations must pass, guaranteeing that all brokers (or all providers) behave identically at the boundary — the property that makes swapping safe.
- **AI-friendly by design.** Because each extension point is a clear contract with contract tests, AI assistants can generate new implementations against a known shape with mechanical verification of correctness.

---

## 9. Folder Ownership

The repository structure mirrors the architecture so the layout itself communicates the design. The repository holds a top-level scaffold (`docs/`, `src/`, `tests/`, `research/`, `experiments/`, `data/`, `notebooks/`, `scripts/`, `config/`). Under `src/algroww/`, the **ring-level packages exist** — `foundation`, `data`, `domain`, `execution`, `research` — each with a `README.md` mapping it to the subsystems in §3–§4; this locks the ring decomposition (which the architecture fixes) in code, not just prose. The *internal module layout within each ring package* is deliberately deferred to **Phase 0** (Foundations & Contracts), because those finer boundaries are a Phase 0 design decision. Conceptual ownership:

- **`docs/`** — Owned by documentation. Holds the numbered, authoritative design lineage rooted in `00_PROJECT_SPEC.md` and this document, plus `GLOSSARY.md` and `adr/`. No code.
- **`src/`** — Owned by the subsystems. Under `src/algroww/`, organized by architectural concern into the ring packages **`foundation` / `data` / `domain` / `execution` / `research`**, so each directory maps to a ring/subsystem in this document. Contracts are placed in clearly discoverable locations (within the relevant ring package) so humans and AI can find the shape to implement against. Module layout *within* each ring package is established in Phase 0.
- **`tests/`** — Owned by the testing strategy. Unit tests per subsystem, contract tests per port, and integration tests for the end-to-end pipeline against fixtures.
- **`research/`** — Owned by exploratory research notes and references; not production code.
- **`notebooks/`** — Owned by interactive exploration. Notebooks are for exploration only; promoted logic graduates into tested `src/` modules and never remains the home of production logic.
- **`experiments/`** — Owned by the Experiment Manager's outputs/artifacts; recorded results separated from reusable source.
- **`data/`** — Owned by the Database/Data layers by reference. Raw, processed, and external data segregated (under `data/raw`, `data/processed`, `data/external`, which are git-ignored), versioned by reference, never mixed into source.
- **`scripts/`** — Owned by operational tooling runnable by a single maintainer.
- **`config/`** — Owned by Configuration. Explicit, version-controlled run parameters; secrets handled securely and never committed.

The top-level structure is stable and growth is additive: new strategies, adapters, and indicators are added as new implementations within the established tree, not by reshaping it.

---

## 10. Communication Between Modules

Subsystems communicate through exactly three sanctioned channels, and no others:

1. **Directed contract calls along the data pipeline (Section 5).** The dominant mode: an inner subsystem is invoked through its contract, returns a result, and the composition root or driving engine (the Backtesting Engine in research; the Live Runtime in paper/live) sequences the stages. Used for the deterministic core pipeline.
2. **The event bus (Section 6).** Used where reactive, decoupled consumers must respond to occurrences without the producer knowing about them. The bus contract is owned by Core Infrastructure.
3. **Injected dependencies (composition root).** Subsystems never construct their collaborators; the composition root wires concrete adapters into ports at startup. This is how mode-awareness (backtest vs. paper vs. live) is achieved without any subsystem branching on mode.

Explicitly **not** sanctioned as communication channels: shared global mutable state, logs (logs are for observation, not data passing), and direct reach-ins to another subsystem's internals. Forbidding these keeps the seams clean and reproducibility intact.

A consequence worth stating: because all wiring happens at the composition root via injection, switching from a backtest to live trading is a *configuration and wiring* change, not a code change inside any subsystem. The Strategy, Portfolio, and Risk engines cannot tell which mode they are running in — and that is exactly the guarantee that makes research trustworthy.

---

## 11. Error Propagation Strategy

Error handling follows the constitution's rule: **fail loudly in research, fail safely in execution.** The strategy differs by context but is uniform in being explicit — silent fallbacks that could mask a wrong number are prohibited everywhere.

- **Typed error taxonomy.** Core Infrastructure defines a shared, typed error taxonomy (e.g., data errors, contract violations, risk rejections, broker errors). Adapters translate vendor/broker-specific failures into this taxonomy at the boundary so inner subsystems never see foreign error types.
- **Research path: fail fast and halt.** In backtesting/research, any anomaly — missing data, a point-in-time violation, an unexpected value — surfaces immediately and stops the run. A plausible wrong number is the worst outcome in research, so the system refuses to continue past an inconsistency.
- **Execution path: fail safe and halt-with-alert.** In live execution, on uncertainty or error the system degrades safely: it stops taking new action, signals a halt (kill-switch), and alerts via Monitoring, rather than proceeding into uncontrolled behavior. A missed opportunity is acceptable; an uncontrolled action is not.
- **Errors propagate up to a decision boundary, never sideways.** An error travels up the call/contract chain to a subsystem capable of deciding what to do (halt the backtest, reject the target, trip the kill-switch). Subsystems do not quietly catch-and-continue.
- **Risk rejections are normal control flow, not errors.** A target rejected by the Risk Engine is an expected, recorded outcome, distinct from a system error. The distinction is explicit in the taxonomy.
- **Every error is observable.** All errors are logged with full context and, where capital-relevant, surfaced to Monitoring. Errors are never swallowed.

---

## 12. Configuration Flow

Configuration is explicit, validated once, and injected — never fetched globally from deep code.

```
  config/ (version-controlled values, secure secret references)
            │  loaded + validated at startup
            ▼
     Configuration subsystem (typed, validated config object)
            │  handed to
            ▼
     Composition Root (Core Infrastructure)
            │  injects the relevant slice into each subsystem at construction
            ▼
   Subsystems receive only the configuration they need (least privilege)
```

Principles:

- **Single source of truth.** All run parameters — instrument universe, cost models, run mode, strategy parameters, environment, secret references — originate in `config/` and pass through the Configuration subsystem. Nothing is hardcoded in subsystem internals.
- **Validate once, at the edge.** Configuration is parsed and validated at startup; invalid configuration fails fast before any run begins. Subsystems receive already-valid, typed configuration and need not re-validate.
- **Injected, not global.** Configuration is supplied at construction via the composition root. Deep internal code never reaches out to a global config singleton; this preserves testability and reproducibility.
- **Versioned with results.** Every experiment records the exact configuration that produced it (Section 19 of the spec), so a result can always be tied to its inputs.
- **Mode lives in configuration, not in logic.** Whether a run is backtest, paper, or live is a configuration/wiring decision resolved at the composition root, not a branch inside any subsystem.

---

## 13. Logging Flow

Logging is a uniform, structured, contextual capability used for observation and audit — never for inter-module data transfer.

```
  Every subsystem ──(structured, leveled log records with run/experiment context)──▶
        Logging subsystem ──▶ structured sinks (files/stores) + Monitoring feed
```

Principles:

- **Structured and correlated.** Logs are structured records carrying correlation context (run id, experiment id, strategy version) injected from the composition root, so a run's entire behavior can be reconstructed and tied to its experiment ledger entry.
- **Leveled and purposeful.** Levels distinguish routine progress from anomalies; capital-affecting and AI-initiated actions are logged in an auditable way (Security philosophy in the spec).
- **Observation, not communication.** Subsystems never pass data to each other via logs. Logging has no influence on control flow.
- **Feeds Monitoring.** The log/event stream is a primary input to Monitoring for liveness and live-vs-expected surveillance.
- **Never swallows errors.** Logging records errors; it does not absorb or hide them.

---

## 14. Research Workflow

The research workflow is how an idea travels through the system. It is orchestrated by the Research Engine and recorded by the Experiment Manager, and it maps directly onto the scientific lifecycle in the constitution.

```
  Idea (captured as a hypothesis in the knowledge base BEFORE code)
        │
        ▼
  Feature Engineering (Feature Engine, point-in-time)
        │
        ▼
  Historical Validation (Backtesting Engine drives the core pipeline,
        deterministic, lookahead-free, realistic Indian-market costs)
        │
        ▼
  Walk-Forward / Out-of-Sample Validation (Research Engine orchestrates,
        multiple-testing accounting applied)
        │
        ▼  every run recorded by Experiment Manager (data+code+config+seeds+results)
  Analytics (performance/risk/attribution; cross-experiment comparison)
        │
        ▼
  Promotion Gate (Research Engine enforces criteria; Risk Engine consulted)
        │
        ▼
  Paper Trading  →  Small Capital  →  Production   (gated transitions)
        │
        ▼
  Continuous Monitoring (live-vs-expected) ──▶ feeds back into Knowledge Base
```

Architecturally important points:

- **The hypothesis is recorded before code exists.** The workflow begins in the knowledge base, not in an untracked notebook.
- **Exploration in notebooks, graduation to tested modules.** Early exploration happens in `notebooks/`; once promising, logic is refactored into tested `src/` subsystems and injected like everything else.
- **Every stage is recorded automatically.** Running a backtest or validation produces an immutable ledger entry with full reproducible context — no manual bookkeeping.
- **Promotion is gated and reversible.** Each transition (especially capital-affecting ones) requires meeting explicit, recorded criteria and passes through the Risk Engine. Strategies can be demoted.
- **The workflow ends in knowledge.** Successes, failures, and observations all become durable knowledge-base entries, so research compounds.

---

## 15. Live Trading Workflow

Live trading reuses the *identical* core pipeline as research; only the injected source and sink differ. This is the architectural payoff of dependency injection and the ports/adapters model. The **Live Runtime (§4.13)** is the driver here — the production mirror of the Backtesting Engine — advancing wall-clock time, dispatching live-data events, and invoking the pipeline on the configured rebalance cadence.

```
  Live Runtime (driver: wall clock, event dispatch, rebalance schedule)
        │
        ▼
  Live Market Data (Data Engine ← live Data Provider adapter)
        │
        ▼
  Feature Generation (same Feature Engine)
        │
        ▼
  Strategy Evaluation (same Strategy Engine — promoted, versioned strategies only)
        │
        ▼
  Portfolio Construction (same Portfolio Engine)
        │
        ▼
  Risk Validation (same Risk Engine — unbypassable, with live limits + kill-switch)
        │
        ▼
  Execution (Execution Engine, live mode ← real Broker adapter, e.g. Upstox)
        │
        ▼
  Fills / Account State (Broker Layer) ──▶ Analytics + Experiment Manager + Monitoring
        │
        ▼
  Continuous Monitoring compares live behavior vs. validated expectations;
        on divergence or breach → alert and/or trip kill-switch (halt Execution)
```

Architecturally important points:

- **Only the edges change.** The live Data Provider adapter replaces the historical one; the real Broker adapter replaces the simulated one; the Live Runtime's wall clock replaces the Backtesting Engine's simulated clock. The Strategy/Portfolio/Risk core is byte-for-byte the same code that was validated.
- **The Live Runtime drives; it does not decide.** As the production pipeline driver, it owns timing, event dispatch, and rebalance scheduling, but contains no strategy/portfolio/risk logic and places no orders itself — it hands approved targets to the Execution Engine.
- **Only promoted, versioned strategies trade.** Live mode runs exactly the validated artifact authorized by the promotion gate; the strategy version is traceable to its validation history.
- **Risk and Monitoring are always on.** The Risk Engine gates every action with live limits; Monitoring continuously checks live-vs-expected and holds the kill-switch.
- **Fail safe.** On error or uncertainty in the live path, the system halts and alerts rather than acting (Section 11).
- **Live results re-enter the ledger.** Live performance is recorded and analyzed exactly like a research result, closing the loop back into the knowledge base.

---

## 16. Future Expansion Strategy

The architecture is built to absorb years of unforeseen additions without structural rewrite. Expansion is always **by adding an implementation of an existing contract**, never by modifying the core.

- **New data provider / new exchange / new market.** Add a Data Provider adapter and any segment/calendar handling in the Data Engine. The core domain is untouched. Indian-market specifics (segments, calendars, corporate actions, index membership) are confined to the Data Engine, so adding a segment or eventually a new market is contained.
- **New broker.** Add a Broker Layer adapter satisfying the broker contract and its contract tests. Execution and the core are untouched.
- **New strategy / new ML model.** Add a Strategy Engine implementation (or a model behind the model contract). Many strategies coexist by design.
- **New feature library / indicator.** Add a Feature Engine implementation against the feature contract.
- **New portfolio method / optimizer.** Add a Portfolio Engine optimizer implementation.
- **New risk rule.** Add a Risk Engine rule implementation; it applies at every gate automatically.
- **New execution mode.** Modes are realized by wiring different adapters at the composition root; adding a mode is a wiring concern, not a core change.
- **Derivatives (futures, then options).** Added as new instrument types and strategy categories against existing contracts, with lot-size/expiry/margin handling localized to the relevant adapters and engines — an extension, not a redesign.
- **Deeper AI participation.** AI integrates through the same contracts and the knowledge base as memory, bounded by guardrails; expanding its role does not require new privileged pathways.

The test of the architecture: *can a capability the original author never imagined be added without touching the core?* If the answer is ever "no," the boundary that failed must be corrected before proceeding.

---

## 17. Architectural Principles

The principles below summarize the rules this blueprint enforces. Each descends from `00_PROJECT_SPEC.md`.

- **Clean architecture / inward dependencies.** Stable abstract core; volatile detail at the edges; dependencies point inward.
- **Separation of concerns.** One responsibility per subsystem, with explicit "never" boundaries.
- **Interface-driven design.** Contracts before implementations; ports and adapters everywhere replaceability is needed.
- **Dependency injection.** Collaborators supplied at the composition root; no subsystem constructs its own dependencies or knows its run mode.
- **Research/production parity.** The same core runs backtest, paper, and live; only injected edges differ.
- **Determinism and point-in-time correctness.** Research is deterministic and lookahead-free by construction.
- **Reproducibility.** Every result is tied to versioned data, code, and configuration via the Experiment Manager.
- **Unbypassable risk.** Nothing reaches execution without the independent Risk Engine.
- **Knowledge compounds.** The pipeline always ends by recording into a permanent, queryable knowledge base.
- **Extensibility by addition.** Growth means new contract implementations, never core edits.
- **No assumption of singularity.** Multiple brokers, providers, exchanges, strategies, portfolio methods, feature libraries, models, and modes are first-class.
- **Observability and honesty.** Structured logging, monitoring, and explicit error handling make behavior auditable and self-deception hard.

---

## 18. Trade-offs and Design Decisions

Every architecture chooses; honesty requires stating what was traded away and why.

- **Indirection vs. simplicity.** Ports, adapters, contracts, and an event bus add layers of indirection that a single quick script would not have. *Decision:* accept the indirection. The cost is more upfront structure; the benefit is broker/vendor independence, testability, and a core that survives years of change. For a multi-year, single-maintainer platform, the indirection pays for itself many times over. The qualifier "event-driven *where appropriate*" limits indirection to seams that benefit.

- **Research velocity over execution latency.** The architecture routes execution through abstraction layers (Execution Engine → Broker Layer → adapter) that add latency relative to calling a broker API directly. *Decision:* accept it. Algroww explicitly optimizes for research throughput and correctness, not microsecond execution; the strategies it targets are insensitive to this latency. This is the central bet of the project, restated structurally.

- **Determinism over raw speed in research.** Enforcing deterministic clocks, seeded randomness, and point-in-time access constrains some performance optimizations. *Decision:* correctness and reproducibility win. A faster backtest that can leak the future is worthless; performance work targets only stages that demonstrably bottleneck iteration, never at the cost of these guarantees.

- **An unbypassable Risk Engine vs. flexibility.** Forcing every target through an independent risk gate removes the ability to "just place this one order." *Decision:* the rigidity is the point. Risk is the last defense for capital and must not be quietly weakened by changes elsewhere.

- **Append-only experiment ledger vs. storage cost.** Recording every experiment immutably with full context consumes storage and discipline. *Decision:* accept the cost. Reproducibility and compounding knowledge are primary assets; a forgotten or un-reproducible result is treated as not having happened.

- **Single composition root vs. local convenience.** Centralizing all wiring at the composition root is less locally convenient than letting subsystems grab what they need. *Decision:* centralize. It is what makes mode-awareness, testability, and research/production parity possible, and it keeps subsystems ignorant of their run mode.

- **Multiple storage technologies vs. one database.** Allowing different stores (time-series, ledger, knowledge base) behind interfaces adds conceptual surface compared to a single database. *Decision:* match storage to access pattern, hidden behind storage contracts, so the choice is swappable and never leaks into the domain.

- **Built for plurality before plurality exists.** Designing for multiple brokers/providers/strategies from day one is more work than hardcoding the first of each. *Decision:* pay it now. Singularity assumptions are the single most common cause of eventual rewrites, and the constitution forbids them. The first broker (Upstox) and first market (NSE/BSE equities) are implementations behind contracts, not assumptions baked into the core.

---

*End of `docs/01_SYSTEM_ARCHITECTURE.md`. This blueprint governs every implementation phase. It must remain consistent with `docs/00_PROJECT_SPEC.md`; where they conflict, the constitution prevails until amended. Subsystem-level design documents derive their structure, boundaries, and dependency rules from this document.*
