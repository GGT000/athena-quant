# Project Algroww — Master Software Requirements Specification (SRS)

> **Document ID:** `docs/00_PROJECT_SPEC.md`
> **Status:** Constitutional / Authoritative
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Supersedes:** All prior informal scope notes
> **Referenced by:** Every subsequent design document, implementation task, and AI coding session

This is the constitutional document for Project Algroww. It defines **what Algroww is**, **why it exists**, and **the architectural philosophy that governs every future decision**. Where a later design document conflicts with this specification, this specification wins until it is formally amended. Implementation-level detail (schemas, class hierarchies, API signatures, deployment topology) deliberately lives in later phase documents; this document constrains those decisions rather than making them.

---

## 1. Executive Summary

Project Algroww is an **AI-assisted quantitative research operating system** for the Indian financial markets. It is built for a single quantitative researcher who needs to discover, validate, compare, optimize, and eventually deploy systematic trading strategies — and to do so repeatedly, rigorously, and reproducibly over a horizon measured in years.

Algroww is explicitly **not** a trading bot. A trading bot takes a fixed, pre-decided strategy and executes it. Algroww is the machinery that exists *before* and *around* that act of execution: the system that generates hypotheses, engineers features, runs historical and walk-forward validation, manages experiments, preserves knowledge, optimizes portfolios, and — only as the final and smallest step — routes orders to a broker. Execution is a leaf node in Algroww's architecture, not its root.

The central design bet of this project is that **research velocity, not execution latency, is the binding constraint** on a single researcher's long-term success. The edge that a small operator can realistically capture in Indian markets comes from finding and validating inefficiencies faster and more honestly than competitors, not from shaving microseconds off order placement. Every architectural decision in this document flows from that bet.

The system is designed to be **broker-independent, data-provider-independent, and strategy-independent** from day one. Initial execution will target Upstox and the initial market focus is NSE/BSE cash equities, ETFs, and index instruments, with futures and options as planned later phases. But no component may assume that there is exactly one broker, one data source, or one strategy. The architecture must absorb new markets, new instruments, new data vendors, and new research techniques without a ground-up rewrite.

Architecturally, Algroww aspires to resemble the internal research platforms of quantitative firms — clean separation between research and execution, an experiment ledger, a reproducible backtesting core, an interface-driven plugin model — while remaining buildable and maintainable by one engineer. This document establishes the principles that make that dual goal (institutional rigor, single-developer scale) achievable.

---

## 2. Vision

The long-term vision is a system where **a single researcher operates with the leverage of a small quant team**. The researcher should spend their scarce cognitive time on the activities that genuinely require human judgment — forming economic intuitions, deciding which hypotheses are worth testing, interpreting why a strategy decays — while Algroww automates everything mechanical, error-prone, or repetitive around those activities.

Concretely, the vision is a platform where:

- Asking "does this idea have an edge?" is cheap, fast, and produces an honest answer with proper statistical and out-of-sample guardrails by default, not as an afterthought.
- Every experiment ever run is permanently recorded, queryable, and comparable, so the researcher never re-runs a dead idea or forgets why a promising one was abandoned.
- Promoting a strategy from notebook to paper trading to small live capital to full production is a controlled, gated progression rather than a risky manual leap.
- New markets, instruments, brokers, and data vendors are added by writing an adapter against a stable interface, not by editing the core.
- AI assistants are first-class collaborators that can safely read the research ledger, propose hypotheses, scaffold strategies, and explain results — bounded by interfaces and guardrails rather than given unconstrained access.

The vision is deliberately multi-year. Algroww is not a weekend project that produces one profitable script; it is an instrument that compounds in value as the body of preserved research grows.

---

## 3. Mission

Algroww's mission is to **maximize the number of high-quality, honestly-validated research iterations a single quantitative researcher can complete per unit of time**, and to ensure that the knowledge produced by those iterations is permanent and compounding.

This mission has three operational commitments:

1. **Reduce the cost of asking a question.** The friction between "I have an idea" and "I have a statistically defensible answer" must be driven as low as possible without sacrificing rigor. Low friction with low rigor is worthless — it produces confident nonsense. High rigor with high friction is also a failure — it produces too few iterations. Algroww must deliver both.
2. **Refuse to let the researcher fool themselves.** Quantitative research is dominated by failure modes that produce attractive-but-false results: lookahead bias, overfitting, survivorship bias, multiple-testing inflation, and data snooping. The platform's job is to make the correct, honest path the *default* path and to make the dishonest shortcuts difficult.
3. **Make knowledge cumulative.** Every backtest, every parameter sweep, every observation, every failure, and every deployed strategy must be captured as a durable, retrievable artifact. The researcher's understanding of the market must monotonically increase over the life of the project.

---

## 4. Problem Statement

A single quantitative researcher working on Indian markets faces a structural disadvantage and a set of recurring, self-inflicted failure modes. Algroww exists to neutralize both.

**The structural problem.** Institutional quant teams have dedicated infrastructure: clean data pipelines, reproducible backtesting engines, experiment-tracking systems, risk frameworks, and execution layers maintained by separate teams. A solo researcher has none of this for free. Without a platform, they spend the overwhelming majority of their time on plumbing — fetching data, cleaning corporate actions, wiring up a broker API, writing one-off backtest loops — and almost none on actual research. The plumbing is also written ad hoc, so it is inconsistent, untested, and silently buggy. The researcher's effective output collapses.

**The honesty problem.** Even when a solo researcher does run experiments, the typical workflow actively encourages self-deception:

- **Lookahead / future leakage:** features accidentally computed using information not available at decision time, producing backtests that cannot be reproduced live.
- **Overfitting:** parameters tuned until the equity curve looks beautiful on the one historical sample available, with no out-of-sample discipline.
- **Survivorship bias:** backtesting only on instruments that exist today, ignoring delisted names.
- **Multiple-testing inflation:** running hundreds of variants and reporting the best, without accounting for the search.
- **Irreproducibility:** results that depend on the exact state of a notebook that has since been edited, so they can never be re-derived or trusted.
- **Knowledge loss:** insights and dead-ends that live only in the researcher's memory or scattered notebooks, so the same mistakes are repeated and the same ground is re-explored months later.

**The Indian-market-specific problem.** Indian markets add their own friction: corporate-action-heavy equities (splits, bonuses, dividends), index reconstitution, circuit limits, lot-size and tick-size rules for derivatives, segment-specific trading calendars and holidays, and a broker/data-vendor landscape that is fragmented and changes over time. A platform that hardcodes any of these assumptions will rot quickly.

Algroww's purpose is to convert this hostile, plumbing-heavy, self-deceiving, region-specific environment into a disciplined research pipeline where the honest path is the default and the infrastructure is written once, tested, and reused.

---

## 5. Project Objectives

The following are the concrete objectives Algroww must satisfy over its lifetime. They are intentionally broad because the platform is intended to last for years; specific phase deliverables live in the roadmap and later design documents.

1. **Provide a reproducible research core.** Any backtest or experiment must be re-runnable from its recorded inputs and configuration to produce bit-for-bit (or statistically identical) results. Reproducibility is a hard requirement, not a feature.
2. **Treat strategies as hypotheses.** The platform must structure the entire workflow around the scientific research lifecycle (Section: Research Philosophy), with explicit, gated transitions between stages.
3. **Be broker-independent.** Order routing, account state, and execution must sit behind a stable broker abstraction. Upstox is the first implementation, not a baked-in assumption.
4. **Be data-provider-independent.** Market data, fundamentals, and corporate actions must arrive through provider-agnostic interfaces so vendors can be swapped or combined.
5. **Be strategy-independent and multi-strategy.** The system must run, compare, and allocate capital across an arbitrary number of strategies simultaneously. Nothing may assume a single strategy.
6. **Support the Indian market structure natively.** Corporate actions, trading calendars, index membership, segments, and instrument metadata for NSE/BSE must be first-class concerns.
7. **Preserve knowledge permanently.** Every experiment, result, observation, and decision must be captured in a durable, queryable research knowledge base.
8. **Enable safe, gated deployment.** Promotion from research → paper → small capital → production must be an explicit, auditable, reversible process with risk controls at each gate.
9. **Be extensible by interface.** New markets, instruments, indicators, models, optimizers, and risk modules must be addable as plugins against stable contracts, without modifying the core.
10. **Be testable end to end.** Every component must be unit-testable in isolation through dependency injection, and the research pipeline must be integration-testable against fixtures.
11. **Integrate AI safely.** AI assistants must be able to participate in the research loop (hypothesis generation, scaffolding, analysis, explanation) within bounded, interface-mediated, auditable roles.
12. **Remain operable by one person.** Operational complexity must stay within the reach of a single maintainer. The platform optimizes for research leverage, not headcount.

---

## 6. Non-Objectives

Explicitly stating what Algroww is **not** is as important as stating what it is. The following are out of scope, and the architecture should not be distorted to accommodate them.

- **Not a high-frequency / low-latency trading system.** Algroww does not compete on execution speed. It will not co-locate, will not optimize for microsecond order paths, and will not sacrifice research-layer clarity for latency. Execution must be *correct* and *robust*, not *fast*.
- **Not a retail "algo trading" product.** Algroww is not a packaged consumer app with a one-click strategy marketplace. It is an internal research instrument for its owner.
- **Not a charting / technical-indicator toolbox.** Indicators are inputs to research, not the product. Algroww is not a TradingView clone and will not center its design on chart interaction.
- **Not a black-box signal service.** Algroww does not sell or consume opaque buy/sell signals. Every signal must be traceable to a reproducible hypothesis and its validation history.
- **Not a multi-tenant SaaS platform.** It is single-operator by design. Multi-user access control, billing, and tenant isolation are non-goals.
- **Not a fully autonomous trading agent.** AI participates in research and assists execution under guardrails; it does not have unsupervised authority to deploy capital. Human gating is mandatory at capital-affecting transitions.
- **Not a guarantee of profit.** Algroww is a tool for *honest discovery*. It improves the probability and quality of finding edges; it does not promise that edges exist or persist.

---

## 7. Project Philosophy

Algroww's philosophy rests on a single reframing: **a trading strategy is a scientific hypothesis about market behavior, and the platform is a laboratory, not a factory.**

A factory takes a known, validated process and runs it at scale to produce output. A laboratory takes uncertain ideas and subjects them to controlled experiments to learn which are true. Most retail trading software is built like a factory — it assumes you already know your edge and just need to run it. Algroww is built like a laboratory, because the hard and valuable part is *finding* the edge, and most ideas tested will fail. The architecture must therefore make failure cheap, fast, honest, and *recorded*, because the failures are themselves valuable data.

This leads to several philosophical commitments that pervade the design:

- **Research is the product; execution is a consequence.** The center of gravity of the system is the research and validation layer. Execution exists to act on conclusions the research layer has reached. We invest design effort proportionally — the backtesting core and experiment ledger get more architectural care than the order router.
- **Honesty by construction.** The system is designed so that the statistically correct workflow (out-of-sample testing, walk-forward validation, accounting for multiple testing, point-in-time data) is the path of least resistance. We do not rely on the researcher's discipline; we encode discipline into the tools.
- **Reproducibility is non-negotiable.** A result that cannot be reproduced did not happen. Every experiment carries enough recorded context — data version, code version, configuration, random seeds — to be re-derived.
- **Knowledge compounds.** The value of the platform is not any single strategy; it is the growing, permanent, queryable body of validated and invalidated knowledge about the market. The architecture treats this knowledge base as a primary asset.
- **The single researcher is the scarce resource.** Every design tradeoff is evaluated against one question: does this increase the number and quality of honest research iterations the researcher can complete? Tooling that saves machine time but costs researcher time is usually the wrong trade.

---

## 8. Design Principles

These principles govern *how the system is structured*. Each is stated with its rationale because a principle without a reason is not actionable.

**Separation of concerns.** Data acquisition, feature engineering, strategy logic, backtesting, portfolio construction, risk management, execution, and experiment tracking are distinct concerns and must live in distinct, independently-evolvable modules. *Why:* These concerns change for different reasons and at different rates — a data vendor swap should never touch strategy logic; a new risk rule should never touch the order router. Coupling them means every change risks every subsystem, which is fatal for a one-person team that cannot afford wide blast radius.

**Interface-driven design.** Every replaceable capability — broker, data provider, strategy, indicator, optimizer, risk module, storage backend — is defined first as an abstract interface (contract), and concrete implementations depend on the contract, not on each other. *Why:* Interfaces are what make broker-independence, data-provider-independence, and strategy-independence real rather than aspirational. They also create natural test seams (mocks/fakes) and let AI assistants generate new implementations against a known shape.

**Modular architecture.** The system is a composition of small, cohesive modules with explicit dependencies, not a monolith with implicit global state. *Why:* Modularity bounds the amount of the system any one change or any one reader must hold in their head — essential for both human maintainability and AI-assisted editing, which both degrade as context grows.

**Event-driven communication where appropriate.** Where components must react to occurrences (a new bar arrives, a signal is generated, an order fills, a risk limit is breached), they communicate through well-defined events rather than direct, tangled call chains. *Why:* Event-driven flow decouples producers from consumers, makes it natural to add new reactive components (e.g., a logger, a monitor, a second risk check) without modifying existing ones, and mirrors the real temporal nature of markets. The qualifier "where appropriate" is deliberate — not everything benefits from indirection, and synchronous, direct calls remain correct for tight, deterministic logic.

**Dependency injection.** Components receive their collaborators (data sources, brokers, clocks, random number generators) from outside rather than constructing them internally. *Why:* DI is the mechanism that makes the previous principles testable and reproducible. It lets a backtest inject a historical data source and a deterministic clock where production injects a live feed and a wall clock, using the *same* strategy code — which is the only way to guarantee research/production parity.

**High testability.** Every unit of logic must be verifiable in isolation, and the research pipeline must be verifiable end-to-end against fixtures. *Why:* In quant research, a silent bug doesn't crash — it produces a plausible, wrong number that the researcher then trades on. Tests are the primary defense against confident, expensive error.

**Extensibility.** Adding a new strategy, market, instrument type, indicator, or model should require *adding* code (a new implementation of a contract), not *modifying* core code. *Why:* The platform must absorb years of unforeseen additions. A design where growth means editing the center is a design that will require a rewrite.

**Maintainability.** Code, configuration, and documentation must remain comprehensible to a single developer (and to AI assistants) months or years after they were written. *Why:* The maintainer of Algroww in year three is the author of Algroww in year one, with no memory of the details. The system must be legible to that future stranger.

**Reproducibility.** Any recorded result must be re-derivable from its recorded inputs. *Why:* See the philosophy section — a non-reproducible result is not a result. This also underpins trust in AI-generated analysis, which must be checkable.

**Strong documentation.** Architecture, interfaces, and decisions are documented as first-class artifacts, with this specification at the root. *Why:* Documentation is the medium through which the single researcher, future contributors, and AI assistants share a coherent mental model. Undocumented intent is intent that will be violated.

**Clean architecture.** Dependencies point inward: stable, abstract core domain logic (strategies, research lifecycle, risk concepts) knows nothing about volatile outer details (specific brokers, vendors, databases, UIs). *Why:* This is what keeps the valuable, slow-changing core insulated from the churn of the outside world, so that swapping Upstox for another broker or one data vendor for another never reaches into the research domain.

---

## 9. Guiding Engineering Principles

Where Section 8 governs structure, these principles govern *day-to-day engineering judgment*.

- **Correctness over speed, in research.** A research result that is fast but wrong is negative value. Optimize the research layer for clarity and correctness first; optimize for performance only where it demonstrably constrains iteration throughput.
- **Determinism by default.** Anything that can be deterministic (clocks, seeds, ordering) should be deterministic in research contexts. Non-determinism is opt-in and explicit, never accidental.
- **Point-in-time everything.** All data access in research must be answerable as "what was knowable at time *t*?" Lookahead is treated as a class of bug to be designed out, not caught by review.
- **Fail loudly in research, fail safely in execution.** During research, surface anomalies immediately and stop — a silent wrong number is the enemy. During execution, degrade safely — prefer halting and alerting over taking uncontrolled action.
- **Explicit over implicit.** Configuration, dependencies, and assumptions are stated explicitly. Hidden global state and magic defaults are prohibited because they break reproducibility and legibility.
- **Small, composable units.** Prefer many small, well-named, single-purpose components over few large ones. Composition is how a solo developer manages complexity.
- **Boundaries are contracts.** The seams between modules are governed by versioned interfaces and documented expectations. Crossing a boundary is a deliberate, typed act.
- **Automate the mechanical, gate the consequential.** Anything repetitive and judgment-free should be automated end to end. Anything that commits capital or changes production behavior must pass through an explicit human-reviewed gate.
- **Optimize for the next reader (human or AI).** Code and docs are written to be understood and safely modified by someone with no prior context — frequently an AI assistant operating against this spec.

---

## 10. High-Level System Overview

At the highest level, Algroww is organized as a set of horizontal layers with strictly inward-pointing dependencies, connected by stable interfaces. The conceptual layering (implementation detail belongs to `01_SYSTEM_ARCHITECTURE.md` and later documents):

```
                         ┌─────────────────────────────────────────┐
                         │      Research & Knowledge Layer          │
                         │  experiment ledger · research lifecycle  │
                         │  hypothesis registry · knowledge base    │
                         └───────────────────┬─────────────────────┘
                                             │ (uses, records)
        ┌────────────────────────────────────┴───────────────────────────┐
        │                     Core Domain Layer                           │
        │  strategy contracts · feature/indicator engine · backtesting    │
        │  engine · portfolio construction · risk management · simulation │
        └───────┬─────────────────────────────────────────────┬──────────┘
                │ (depends on abstract contracts only)         │
   ┌────────────┴───────────┐                      ┌───────────┴────────────┐
   │   Data Access Layer    │                      │    Execution Layer     │
   │  data provider iface · │                      │  broker iface · order  │
   │  market data · funda-  │                      │  router · account /    │
   │  mentals · corp actions│                      │  position state        │
   └────────────┬───────────┘                      └───────────┬────────────┘
                │ (adapters)                                    │ (adapters)
   ┌────────────┴───────────┐                      ┌────────────┴───────────┐
   │  Data Providers        │                      │  Brokers               │
   │  (vendor adapters)     │                      │  (Upstox, future …)    │
   └────────────────────────┘                      └────────────────────────┘
```

Key properties of this overview:

- **The Research & Knowledge layer sits at the top** and is the reason the system exists. It orchestrates the research lifecycle, records every experiment, and owns the permanent knowledge base. It depends on the core domain through interfaces but is never depended upon by lower layers.
- **The Core Domain layer is stable and abstract.** It contains the concepts that change slowly: what a strategy *is*, how a backtest *works*, how a portfolio is *constructed*, how risk is *measured*. It depends only on abstract data and execution contracts — never on a specific vendor or broker.
- **Data Access and Execution are symmetric "ports."** Each exposes a stable interface inward and accepts pluggable adapters outward. Swapping a data vendor or adding a broker is an adapter-level change that the core never sees.
- **Adapters are the only place vendor-specific knowledge lives.** Upstox quirks, a particular data vendor's corporate-action format, NSE/BSE segment conventions — all confined to the adapter layer.
- **The same core runs research and production.** Because data and execution are injected, a backtest wires the core to a historical data adapter and a simulated broker; live trading wires the identical core to a live data adapter and the Upstox broker adapter. This guarantees research/production parity.

---

## 11. Core System Components

Each component below is defined by *responsibility and contract*, not implementation. Concrete designs are deferred to later documents.

> **This is a *conceptual* grouping, not the exhaustive subsystem catalog.** It names the components most salient to understanding *what Algroww is*, and it deliberately folds some foundation concerns together and omits others (e.g., Logging, Core Infrastructure, the Database Layer, and the separation of the Live Runtime from the Backtesting Engine) to keep the constitution readable. The **authoritative, complete subsystem catalog with exact boundaries is `01_SYSTEM_ARCHITECTURE.md` §3–§4**; where the two differ in completeness, doc 01 governs.

1. **Data Provider Abstraction.** Defines provider-agnostic contracts for historical and live market data, fundamentals, instrument metadata, and corporate actions. Guarantees point-in-time access semantics. Reconciles multiple vendors behind one interface and isolates Indian-market specifics (segments, trading calendars, index membership).

2. **Corporate Actions & Instrument Master.** Maintains a canonical, point-in-time instrument universe for NSE/BSE — including delisted instruments to defeat survivorship bias — and a corporate-action history (splits, bonuses, dividends, symbol changes) used to construct adjusted and unadjusted series correctly.

3. **Feature / Indicator Engine.** Computes features and indicators from raw data under strict point-in-time discipline. Indicators are pluggable implementations of a feature contract so new ones are added without touching the core.

4. **Strategy Abstraction.** Defines what a strategy is: a contract that consumes features/data and a clock and emits signals/target positions, with no knowledge of how it will be backtested or executed. Many strategies coexist; each is an independent, testable unit.

5. **Backtesting & Simulation Engine.** Replays historical data through strategies deterministically, with a simulated clock, realistic cost/slippage/lot-size modeling appropriate to Indian markets, and guaranteed absence of lookahead. This is the heart of the research layer and receives the most architectural care.

6. **Walk-Forward & Validation Framework.** Orchestrates out-of-sample and walk-forward evaluation, parameter robustness checks, and accounting for multiple testing — encoding statistical honesty as the default path.

7. **Portfolio Construction & Optimization.** Combines signals from multiple strategies into target portfolios subject to constraints; supports pluggable optimizers. Treats capital allocation across strategies as a first-class concern.

8. **Risk Management.** Defines and enforces risk concepts (exposure limits, drawdown controls, position sizing rules, kill-switches) as a distinct layer that both research and execution consult. Risk rules are pluggable and apply at every promotion gate.

9. **Execution / Broker Abstraction.** Provides a broker-agnostic contract for order placement, modification, cancellation, fills, and account/position state. Upstox is the first adapter. A simulated broker adapter mirrors the same contract for paper trading and backtesting.

10. **Experiment Tracking & Research Ledger.** Records every experiment with its full reproducible context (data version, code version, configuration, seeds, results). Enables comparison across experiments and prevents re-running dead ideas.

11. **Knowledge Base.** The permanent, queryable store of hypotheses, results, observations, failures, and deployed strategies — the cumulative memory of the project (see Section: Knowledge Preservation).

12. **Orchestration & Research Lifecycle Manager.** Drives strategies through the gated lifecycle (idea → … → production → monitoring), enforcing that each transition meets its criteria.

13. **Monitoring & Live Performance Surveillance.** Continuously compares live behavior of deployed strategies against their validated expectations and raises alerts on divergence (a signal of decay or a bug).

14. **AI Integration Surface.** A bounded, interface-mediated set of capabilities through which AI assistants read the ledger/knowledge base, propose hypotheses, scaffold strategy/indicator implementations, and explain results — always within guardrails and never with unsupervised capital authority.

15. **Configuration & Environment Management.** Centralizes explicit configuration (instruments, costs, credentials via secure means, run parameters) so that runs are reproducible and environment-specific concerns are isolated from logic.

---

## 12. Long-Term Roadmap

This is a *philosophical* roadmap — sequencing of capability, not dated commitments. Detailed milestones, status tracking, and any dated commitments live in `99_ROADMAP.md` and phase design documents; this section owns the *ordering and its rationale*, and prevails over the roadmap on questions of sequencing and intent.

- **Phase 0 — Foundations & Contracts.** Establish the layered architecture, the core interfaces (data provider, broker, strategy, risk, storage), dependency-injection conventions, configuration, and the experiment-ledger skeleton. Nothing trades; everything that follows depends on these seams being right.
- **Phase 1 — Reproducible Research Core.** Build the data access layer (Indian equities/ETFs/indices), the instrument master and corporate-action handling, the feature engine, and a deterministic backtesting engine with realistic Indian-market cost modeling. Deliver honest single-strategy backtests with full reproducibility.
- **Phase 2 — Validation & Knowledge.** Add walk-forward/out-of-sample validation, multiple-testing accounting, the research lifecycle manager, and the permanent knowledge base. Make statistical honesty and knowledge preservation the default.
- **Phase 3 — Multi-Strategy & Portfolio.** Support many concurrent strategies, portfolio construction/optimization across them, and a unified risk layer. Capital allocation becomes a first-class research question.
- **Phase 4 — Paper & Controlled Live Execution.** Implement the Upstox broker adapter and the simulated broker, paper trading, and gated promotion to small live capital with full monitoring and kill-switches.
- **Phase 5 — Surveillance & Automation.** Continuous live-vs-expected monitoring, automated decay detection, and automation of the mechanical parts of the research loop.
- **Phase 6 — Advanced Research & ML.** Machine-learning-driven feature discovery and modeling, deeper AI participation in hypothesis generation, and broadened instrument coverage.
- **Phase 7 — Derivatives Expansion.** Futures and then options, with the lot-size, expiry, and margin machinery they require — added as new instrument adapters and strategy types against the existing contracts, not as a rewrite.

The ordering reflects the core philosophy: **the research and validation machinery is built before execution**, because executing on un-validated research is the most expensive mistake the platform could enable.

---

## 13. Technology Stack Rationale

This document constrains technology choices by *criteria*, leaving specific selections to phase documents where they can be revisited as the ecosystem evolves. Choices must be justified against these criteria:

- **Research ergonomics first.** The primary language/stack must have a deep, mature ecosystem for numerical computing, data manipulation, statistics, and machine learning, and must be productive for interactive, exploratory research. For quantitative research this strongly favors the Python data ecosystem (e.g., the array/dataframe/stats/ML libraries), which is why the repository is scaffolded around it. *Rationale:* research velocity is the binding constraint, and fighting an immature numerical ecosystem destroys velocity.
- **Strong interface/typing discipline at the seams.** Whatever the language, module boundaries must be expressible as explicit contracts (typed interfaces/protocols) so that interface-driven design and DI are enforceable and AI-generated implementations have a checkable shape.
- **Reproducibility-friendly tooling.** The stack must support deterministic execution, pinned dependencies, and isolated environments so any result can be re-derived. Environment and dependency management are part of the architecture, not an afterthought.
- **Testability.** First-class unit and integration testing with easy mocking/faking of injected dependencies is mandatory.
- **Storage chosen per access pattern, behind interfaces.** Time-series market data, the experiment ledger, and the knowledge base have different access patterns and may use different storage technologies — but all sit behind storage interfaces so the choice is swappable and never leaks into the domain.
- **Boring where it matters, modern where it pays.** Prefer mature, well-understood technology for the load-bearing core (data, backtesting, persistence). Reserve newer or specialized technology for places where it delivers a concrete research-velocity advantage.
- **Single-operator operability.** The operational surface (deployment, scheduling, monitoring) must be runnable and debuggable by one person. Avoid technology that assumes a platform team.

No technology choice may violate the architectural principles in this document. A faster library that forces lookahead-prone access patterns or breaks reproducibility is rejected regardless of its benchmarks.

---

## 14. Coding Standards

These standards exist to keep the codebase legible and safely modifiable by a single human and by AI assistants over years.

- **Contracts before implementations.** Define the interface and its documented expectations before writing a concrete implementation. Every replaceable capability begins as an abstract contract.
- **Explicit dependencies.** Components declare and receive their collaborators via dependency injection. No component constructs its own data source, broker, clock, or RNG internally.
- **No hidden global state.** State that affects behavior is passed explicitly. Global mutable state is prohibited because it breaks reproducibility and testability.
- **Strong typing at boundaries.** Inter-module boundaries are typed and documented. Internal implementation may be more flexible, but the seams are strict.
- **Determinism discipline.** Any nondeterministic dependency (time, randomness, ordering) is injected and seedable. Research code defaults to deterministic.
- **Point-in-time correctness as a coding rule.** Data access code must be structured so that "using future information" is hard to express, not merely discouraged.
- **Small, single-purpose units with descriptive names.** Functions and modules do one thing. Names communicate intent so the next reader needs no external context.
- **Comments explain *why*, not *what*.** Code should be self-explanatory in *what* it does; comments are reserved for non-obvious rationale, invariants, and the reasoning behind a choice.
- **Errors are explicit and typed.** Failures surface clearly; silent fallbacks that could mask wrong numbers are forbidden in the research path.
- **Consistency over personal preference.** A single, enforced style (formatting, linting, import order) applied uniformly, so the codebase reads as if written by one mind.

---

## 15. Documentation Standards

Documentation is the shared mental model that lets the researcher, future contributors, and AI assistants operate coherently.

- **This specification is the root.** All design documents reference and must remain consistent with `00_PROJECT_SPEC.md`. Numbered documents (`01_…`, `02_…`) descend from it with increasing specificity.
- **Document the why, not just the what.** Design documents must record the reasoning and the rejected alternatives, not only the chosen design. Future readers need to know *why* a path was taken to safely change it.
- **Interfaces are documented contracts.** Every public interface carries a clear statement of its responsibilities, guarantees, and expectations of callers and implementers.
- **Architecture Decision Records.** Significant, hard-to-reverse decisions are captured as dated, immutable decision records so the evolution of the architecture is auditable.
- **Documentation lives with the code and is versioned with it.** Docs are part of the repository and evolve through the same review process as code; stale documentation is treated as a defect.
- **Written for a context-free reader.** Documents assume the reader (human or AI) has no prior memory of the project beyond this spec. Implicit knowledge is written down.
- **Separation of concern in docs, too.** Constitutional/philosophical content (this document) stays free of implementation detail; implementation detail stays in phase documents. This boundary is itself enforced.

---

## 16. Testing Philosophy

In quantitative research the cost of an undetected bug is not a crash — it is a *plausible wrong number that gets traded*. Testing is therefore a core risk control, not a quality nicety.

- **Unit tests for every logic unit.** Each component is testable in isolation via injected fakes/mocks. Indicators, cost models, risk rules, portfolio logic, and adapters all have isolated tests.
- **Determinism is testable.** Because research code is deterministic and seedable, tests can assert exact results, making regressions visible immediately.
- **Property and invariant testing for the research core.** The backtesting engine is tested for the invariants that matter most — *no lookahead*, *no survivorship leakage*, conservation of cash/positions, correct corporate-action handling — using property-based and golden-file tests, not just example cases.
- **Integration tests against fixtures.** The end-to-end research pipeline (data → features → strategy → backtest → metrics) is exercised against fixed datasets that produce known results, so the whole pipeline's correctness is continuously verified.
- **Adapter contract tests.** Every broker and data-provider adapter is verified against a shared contract test suite, so all implementations behave identically at the interface — the guarantee that makes broker/vendor swapping safe.
- **Research/production parity tests.** Because the same core runs both, tests assert that a strategy produces consistent behavior under the simulated and live wirings.
- **Tests as honesty enforcement.** A new validation rule (e.g., point-in-time access) is encoded as a test that fails when violated. The platform's statistical discipline is, wherever possible, mechanically enforced.

The testing strategy is risk-weighted: the backtesting engine, data correctness, and risk layer receive the deepest testing because errors there are the most expensive; peripheral tooling receives proportionally less.

---

## 17. Repository Organization Philosophy

The repository structure mirrors the architecture so that the layout itself communicates the design. (The current scaffold — `docs/`, `src/`, `tests/`, `research/`, `experiments/`, `data/`, `notebooks/`, `scripts/`, `config/` — reflects this intent.)

- **Structure follows the layers and concerns.** Source is organized by architectural concern (data access, core domain, execution, research/knowledge), not by incidental grouping. A reader can map a directory to a layer in this document.
- **Interfaces are discoverable and central.** Contracts live in clearly identified locations so that both humans and AI assistants can find the shape to implement against.
- **Research artifacts are separated from production code.** Exploratory notebooks and experiment outputs live apart from the tested, reusable source. Notebooks are for exploration; promoted logic graduates into tested modules.
- **Data is segregated and never code.** Raw, processed, and external data live in dedicated locations, are versioned by reference, and are never mixed into source. Reproducibility depends on knowing exactly which data version produced a result.
- **Documentation is a first-class top-level concern.** `docs/` holds the numbered, authoritative design lineage rooted in this file.
- **Configuration is explicit and centralized.** Run parameters and environment configuration live in dedicated, version-controlled locations (with secrets handled securely and never committed).
- **The structure is stable; growth is additive.** New strategies, adapters, and indicators are added within the existing structure as new implementations of contracts, not by reshaping the tree.

---

## 18. Development Workflow

The workflow is designed for a single researcher (frequently collaborating with AI assistants) to make safe, reproducible progress.

- **Idea is captured before code.** A new research direction begins as a recorded hypothesis in the ledger/knowledge base, not as an untracked notebook.
- **Explore in notebooks, graduate to modules.** Initial exploration happens in notebooks; once an idea shows promise, its logic is refactored into tested, injected, reusable source. Notebooks are never the home of production logic.
- **Contracts first for new capabilities.** Adding a broker, vendor, indicator, or optimizer starts by implementing the relevant interface and its contract tests.
- **Every change is reviewed against this spec.** Whether authored by the researcher or an AI assistant, changes are evaluated for consistency with these principles before acceptance.
- **Experiments are recorded automatically.** Running a backtest or validation produces a permanent ledger entry with full reproducible context, with no extra manual bookkeeping.
- **Promotion is gated.** Moving a strategy along the lifecycle (Section: Research Philosophy) requires meeting explicit, recorded criteria at each gate — especially the capital-affecting ones.
- **AI participates within guardrails.** AI assistants scaffold, analyze, and propose; the researcher reviews and owns consequential decisions. AI operations are auditable.
- **Continuous verification.** Tests and validation run as part of the routine loop so regressions and honesty violations are caught immediately, not at deployment.

---

## 19. Versioning Strategy

Reproducibility requires that *everything which can affect a result is versioned*, not just the code.

- **Code versioning.** Source is version-controlled; every recorded experiment references the exact code version that produced it.
- **Interface/contract versioning.** Public interfaces are versioned so that adapters and dependents can evolve without silent breakage. Breaking a contract is a deliberate, visible event.
- **Data versioning.** Datasets are versioned by reference so that a result can be tied to the exact data snapshot (including corporate-action state) used to produce it. "Which data?" must always have a precise answer.
- **Configuration versioning.** Run configuration is versioned alongside experiments; a result records the configuration that generated it.
- **Strategy versioning.** A strategy carries a version through its lifecycle, so that a live strategy's behavior can be traced to the exact validated artifact that authorized its deployment.
- **Document versioning.** Design documents, including this one, are versioned; amendments to the constitution are explicit and dated.
- **Semantic intent.** Versioning communicates compatibility intent (breaking vs. additive vs. fix) at every level — code, contracts, and data — so a single maintainer can reason about the impact of upgrades.

The litmus test for the versioning strategy: *given a result from a year ago, can it be reproduced exactly?* If any input is unversioned, the answer is no, and the strategy is incomplete.

---

## 20. Security Philosophy

Even as a single-operator system, Algroww handles broker credentials and can move real capital, so security is a first-class concern proportioned to those stakes.

- **Credentials are never in code or history.** Broker and vendor secrets are supplied through secure, external mechanisms and never committed. The repository must remain safe to share.
- **Least privilege.** Components — and AI assistants — receive only the access they need. The research layer does not get execution authority by default; AI does not get unsupervised capital authority at all.
- **Execution authority is gated and revocable.** The path from research to live orders passes through explicit gates, and a kill-switch can halt execution immediately.
- **Isolation of the execution surface.** The components that can place real orders are minimized, isolated, and most heavily scrutinized, so the blast radius of a compromise or bug is contained.
- **Auditability.** Capital-affecting actions and AI-initiated operations are logged in a way that supports after-the-fact review.
- **Fail safe, not open.** On uncertainty or error in the execution path, the system halts and alerts rather than proceeding. A missed opportunity is acceptable; an uncontrolled action is not.
- **Defense in depth.** Risk limits, gates, monitoring, and kill-switches are layered so that no single failure leads directly to uncontrolled capital action.

---

## 21. Performance Philosophy

Algroww's performance philosophy follows directly from its central bet: **optimize for research velocity, not execution latency.**

- **The metric that matters is research throughput.** The performance question is "how many honest research iterations can the researcher complete per unit time?" — not "how fast can we place an order?" Backtest and validation turnaround is the latency that actually constrains progress.
- **Optimize the research core where it constrains iteration.** Backtesting and feature computation over large historical universes can become the bottleneck on iteration speed; these are the legitimate targets for performance work — but never at the cost of correctness or point-in-time discipline.
- **Execution latency is explicitly a non-goal.** The platform does not pursue microsecond execution. Execution must be correct, robust, and observable; "fast enough to act on a research conclusion" is the bar, and that bar is low for the strategies Algroww targets.
- **Correctness gates optimization.** No performance optimization may compromise reproducibility, determinism, or lookahead-freedom. A faster backtest that can leak the future is worthless.
- **Measure before optimizing.** Performance work is driven by evidence that a specific stage bottlenecks research throughput, not by speculation. Premature optimization that complicates the core is rejected.
- **Scale to the universe, not to the millisecond.** Where scaling matters, it is about handling broad instrument universes and long histories efficiently, enabling more and bigger experiments — the dimension that compounds research output.

---

## 22. Extensibility Philosophy

Algroww must absorb years of unforeseen additions — new markets, instruments, brokers, vendors, indicators, models, optimizers, and risk rules — without structural rewrites. Extensibility is therefore an architectural mandate, not a feature.

- **Extension by implementation, not modification.** New capabilities are added as new implementations of existing contracts. The core is closed to modification and open to extension. If adding a strategy or a broker requires editing the core, the design has failed.
- **Stable contracts are the extension points.** Every axis of anticipated growth (broker, data provider, strategy, instrument type, indicator, optimizer, risk module, storage) has a deliberate, stable interface designed to outlast its implementations.
- **No assumption of singularity.** Nowhere may the code assume exactly one strategy, one broker, one vendor, one market, or one instrument type. Plurality is the default everywhere.
- **Indian-market specifics are isolated, not pervasive.** Segment rules, calendars, corporate actions, lot sizes, and index membership are confined to well-bounded components, so supporting a new segment or eventually a new market is a contained change.
- **Derivatives are an extension, not a redesign.** Futures and options must be addable as new instrument types and strategy categories against the existing contracts. The architecture anticipates them without baking them in prematurely.
- **AI-friendly extension.** Because extensions are implementations of clear contracts, AI assistants can safely generate new indicators, strategies, or adapters against a known shape, with contract tests verifying correctness.

The test of extensibility: *can a capability the original author never imagined be added without touching the core?* The architecture must make the answer "yes."

---

## 23. AI Integration Philosophy

AI is integral to Algroww — it is in the name's spirit (*AI-assisted research operating system*) — but it is integrated under strict principles, because AI that can quietly produce wrong research or move capital is dangerous.

- **AI as a research collaborator, not an autonomous trader.** AI assists with hypothesis generation, literature/idea synthesis, feature and strategy scaffolding, parameter exploration, result interpretation, and explanation. It does **not** have unsupervised authority to deploy capital. Capital-affecting decisions remain human-gated.
- **Interface-mediated and bounded.** AI participates through the same contracts and guardrails as any other component. It reads the ledger and knowledge base and writes proposals; it does not get privileged, unconstrained access to the system.
- **Every AI contribution is checkable.** Because the platform is reproducible and contract-tested, AI-generated strategies, indicators, and analyses can be independently verified. AI proposals are subject to the same validation rigor as human ones — no idea, regardless of origin, skips the research lifecycle.
- **AI amplifies honesty, not just speed.** A core role for AI is to *catch* the researcher's self-deception — flagging potential lookahead, overfitting, multiple-testing inflation, or inconsistencies with prior recorded experiments — turning AI into an ally of statistical discipline.
- **The knowledge base is AI's memory.** The permanent research ledger is what lets AI assistants reason with the full history of the project rather than a single conversation, so AI contributions compound alongside the researcher's.
- **Auditable and reversible.** AI-initiated actions are logged and reversible; nothing an AI does is opaque or unrecoverable.
- **This specification governs AI too.** AI coding sessions operate against this document. The principles here constrain AI-generated code exactly as they constrain human-written code.

---

## 24. Success Metrics

Algroww's success is measured against its mission (research leverage and cumulative knowledge), not against the P&L of any single strategy. A strategy can lose money and the project can still be succeeding if the research process was honest and the knowledge was preserved.

**Process and platform metrics (primary):**

- **Research iteration throughput.** How many complete, honestly-validated hypothesis tests the researcher can run per unit time — and whether this increases as the platform matures.
- **Reproducibility rate.** The fraction of recorded results that can be re-derived exactly from their recorded inputs. Target: effectively 100%.
- **Honesty enforcement coverage.** The degree to which lookahead, survivorship, and multiple-testing protections are mechanically enforced rather than relying on researcher vigilance.
- **Knowledge retention.** Whether every experiment, failure, and decision is captured and queryable — measured by the absence of repeated dead-end work and the ability to answer "have we tried this before?" instantly.
- **Time-to-first-honest-answer.** The latency from "I have an idea" to "I have a statistically defensible result," which the platform should drive steadily down.
- **Extensibility friction.** The effort required to add a new broker, vendor, instrument, or indicator — which should remain low and roughly constant as the system grows.
- **Promotion safety.** Whether strategies that reach live capital behaved in line with their validated expectations (and whether divergences were detected promptly).

**Outcome metrics (secondary, contextual):**

- **Strategy survival.** How well deployed strategies hold up out-of-sample and live versus their backtests — a measure of the *validation process's* quality, not just the strategy's.
- **Capital outcomes.** Risk-adjusted performance of deployed capital, interpreted always in the context of process quality.

The hierarchy is deliberate: a platform that produces honest negative results efficiently is succeeding; a platform that produces a lucky win through a process that cannot be reproduced or trusted is failing.

---

## 25. Future Vision

In its mature form, Algroww is the durable research instrument that makes a single quantitative researcher dramatically more effective than the sum of their individual scripts and notebooks could ever be. The long-horizon picture:

- **A compounding knowledge asset.** Years of preserved hypotheses, validations, failures, and deployed strategies form a body of market knowledge that no fresh start could replicate. The researcher's understanding of Indian markets is encoded in a durable, queryable form, and every new question is answered against that accumulated context.
- **Research at the speed of thought, with institutional rigor.** Forming and honestly testing a hypothesis becomes a fluid, low-friction act, while the statistical guardrails that institutions take for granted are always on by default.
- **A living portfolio of strategies.** Many validated strategies run concurrently, combined and risk-managed at the portfolio level, with capital allocated by evidence and continuously surveilled for decay.
- **AI as a genuine research partner.** AI assistants, grounded in the knowledge base and bound by the platform's guardrails, propose ideas, catch self-deception, scaffold implementations, and explain results — multiplying the researcher's reach without ever escaping human gating on capital.
- **Graceful expansion across markets and instruments.** Equities, ETFs, and indices first; futures and options later; potentially new segments and venues — each absorbed through adapters and new contract implementations, never through a rewrite.
- **Longevity by design.** Because the architecture insulates a stable, abstract core from volatile external details, Algroww survives broker changes, vendor changes, and shifts in technique over many years, remaining maintainable by one person throughout.

Algroww's enduring purpose is constant across all of this: to be a **research operating system** that turns the lonely, plumbing-heavy, self-deception-prone work of solo quantitative research into a disciplined, reproducible, cumulative, AI-amplified scientific practice — and thereby to maximize the chance of discovering, and the confidence of acting on, genuine inefficiencies in the Indian markets.

---

*End of `00_PROJECT_SPEC.md`. This document is constitutional. Amendments must be explicit, dated, and consistent with the principles herein. All descendant design documents derive their authority from, and must remain consistent with, this specification.*
