# Project Algroww — Backtesting & Simulation Architecture

> **Document ID:** `docs/03_BACKTESTING_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (backtesting & simulation)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02_DATA_ARCHITECTURE.md` (data layer)
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Backtesting Engine, Simulation Clock, Simulated Broker, Cost/Slippage/Fill Models, Backtest Event Loop, Result Capture

This document specifies the **backtesting and simulation layer** of Algroww — the engine at the heart of the research platform. It answers one question: **how does Algroww replay history through a strategy such that the result is deterministic, free of lookahead, economically realistic for Indian markets, and reproducible byte-for-byte?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no algorithms — those belong to the implementation phase that descends from this document. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why the Backtesting Engine Is the Heart of Algroww

The constitution states that Algroww optimizes for **research velocity, not execution latency**, and that a trading strategy is a **scientific hypothesis**. The backtesting engine is the instrument that tests those hypotheses. It is where an idea first meets historical reality, and it is the single most consequential piece of infrastructure in the platform — because **almost every decision the researcher makes will be based on a backtest result.**

This creates an asymmetry that shapes the entire design: a backtesting bug does not announce itself. It does not crash or throw. It produces a *plausible, attractive, wrong* equity curve that the researcher then trusts, funds, and deploys. The cost of a silent backtest defect is therefore measured in real capital and wasted months, not in a stack trace. Consequently, the backtesting engine is engineered around a single obsession: **making it impossible to accidentally produce a dishonest result.**

Three properties are non-negotiable and everything else is subordinate to them:

1. **No lookahead.** At every simulated instant, a strategy may see only what was genuinely knowable then.
2. **Determinism.** The same inputs produce the same outputs, every time, exactly.
3. **Reproducibility.** Any past result can be regenerated from its recorded inputs.

Speed matters only *after* these three hold. A fast backtest that can leak the future is worthless; a correct backtest that is merely fast enough is the goal.

---

## 2. Relationship to the Rest of the Architecture

The backtesting engine does not reimplement the trading pipeline — it **drives the real one**. This is the architectural payoff established in `01_SYSTEM_ARCHITECTURE.md`: the Feature → Strategy → Portfolio → Risk core is identical in research and in production, and the backtester simply wires that core to historical inputs and a simulated broker.

```
   Backtesting Engine (driver)
        │  advances a Simulated Clock, sets as-of knowledge time K = simulated "now"
        ▼
   Data Engine (doc 02, point-in-time serving path)  ← historical, survivorship-free, action-correct
        ▼
   Feature Engine  →  Strategy Engine  →  Portfolio Engine  →  Risk Engine   (the SAME core as live)
        ▼
   Execution Engine (backtest mode)  →  Simulated Broker  (fills, costs, slippage)
        ▼
   Result Capture  →  Experiment Manager (doc 01) / Knowledge Base
```

Key consequences:

- **The backtester owns *orchestration and simulation*, not *strategy logic*.** It sequences time and simulates the market's response to orders. It never contains a strategy, a portfolio method, or a risk rule.
- **Research/production parity is enforced structurally.** Because the middle of the pipeline is the same code, a strategy that backtests cannot silently behave differently live except through the deliberately-swapped edges (data source, clock, broker).
- **The Data Engine's point-in-time contract is the anti-lookahead foundation.** The backtester's job is to *use that contract correctly* by binding the as-of knowledge time to its simulated clock (Section 4).
- **The Simulated Broker mirrors the real Broker Layer contract.** This is what makes the Execution Engine mode-agnostic and lets paper/live reuse the identical execution path.

---

## 3. Subsystem Boundaries Within the Backtesting Layer

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Backtesting Engine** | The simulation driver: sequences time, orchestrates the core pipeline per step, enforces the no-lookahead and determinism invariants. | Contain strategy/portfolio/risk logic; read wall-clock time; use ambient nondeterminism. |
| **Simulation Clock** | The authoritative notion of "now" during a backtest; the single source of the as-of knowledge time. | Advance non-monotonically; be bypassed by any component reading real time. |
| **Event Scheduler / Loop** | Deterministic ordering and dispatch of simulated events (bar arrival, signal, order, fill). | Introduce nondeterministic ordering; process events out of causal order. |
| **Simulated Broker** | Simulates order acceptance, fills, partial fills, rejections, and account/position state against the real Broker Layer contract. | Fill using future prices; diverge from the broker contract's shape. |
| **Cost / Slippage / Fill Models** | Model Indian-market transaction costs, slippage, and fill feasibility (liquidity, circuit limits, lot/tick rules). | Assume zero/frictionless execution; use information unavailable at fill time. |
| **Result Capture** | Assemble the complete, reproducible record of a backtest (inputs, config, seeds, data snapshot, outputs) for the Experiment Manager. | Omit any input needed for reproduction; mutate a recorded result. |

The **Backtesting Engine is the only component that sequences the run.** The core pipeline subsystems (Feature/Strategy/Portfolio/Risk) are consumed through their contracts and are unaware they are being backtested.

---

## 4. The No-Lookahead Model

Lookahead — letting a strategy use information from the future — is the single most common and most destructive class of backtesting bug. Algroww designs it out structurally rather than relying on reviewer vigilance.

### 4.1 The clock is the source of truth for "now"
The Simulation Clock holds the current simulated instant, `K`. It is **injected** into the pipeline (per the dependency-injection principle), so no component reads wall-clock time. Every data access the strategy triggers flows through the Data Engine with **as-of knowledge time = K**. By construction (doc 02's bitemporal serving path), the Data Engine can only return facts that were knowable by `K`. The strategy therefore *cannot express* a query that sees the future — the seam simply does not permit it.

### 4.2 Decision/execution time separation
A backtest step distinguishes two instants that naive loops conflate:

- **Decision time** — when the strategy observes data and emits intent. At decision time, only information with knowledge time ≤ current bar is available. In the v1 default convention, decisions use data up to and including that day's close.
- **Execution time** — when the resulting order can actually fill. Orders decided on bar *t* fill at the *next* feasible opportunity, never at the same price the decision was based on. In the v1 default convention, that is the **next session's open**.

This separation prevents the classic "decide and fill at the same close" lookahead, which silently inflates returns. The **v1 default is decide-on-close / fill-at-next-open** (see Section 13); the convention is configurable for strategies that legitimately need another, but the *separation itself* is mandatory and enforced by the event ordering (Section 6).

### 4.3 Point-in-time features, not just prices
Because features are computed through the Feature Engine, which itself consumes the Data Engine under the same `K`, derived features (moving averages, ranks, cross-sectional z-scores, ML inputs) inherit lookahead-freedom automatically. A feature cannot incorporate a future bar because the data to compute it does not exist at `K`. This is why the constitution insists features never bypass the Data Engine.

### 4.4 Corporate-action and universe correctness at K
The as-of `K` also governs corporate actions and universe membership (doc 02): adjustment factors known only after `K` are invisible, and the tradable universe at `K` is the survivorship-free set that was actually live then. A backtest on the Nifty 500 uses the constituents as of each historical date, not today's members.

---

## 5. The Determinism Model

Determinism means: **given identical inputs, configuration, data snapshot, and seeds, a backtest produces byte-identical outputs on every run and every machine.** This is what makes results trustworthy, comparable, and debuggable, and it is a precondition for reproducibility.

Sources of nondeterminism are eliminated or controlled:

- **Time is injected, never ambient.** The Simulation Clock is the only "now"; nothing reads the wall clock.
- **Randomness is seeded and injected.** Any stochastic element (e.g., a randomized slippage model, an ML model with random initialization, Monte-Carlo perturbations) receives an injected, seeded random source. The seed is recorded and reproducible. No component calls a global RNG.
- **Ordering is total and explicit.** The Event Scheduler imposes a deterministic total order on simultaneous events (Section 6), so "which of two same-timestamp events happened first" is never left to chance, hash ordering, or thread scheduling.
- **Iteration order is stable.** Universe iteration, cross-sectional operations, and any collection traversal use stable, defined orderings so results do not depend on incidental data-structure ordering.
- **No shared mutable global state.** Per the blueprint, state is passed explicitly; a backtest run is a self-contained, isolated computation.
- **Concurrency, if used, is determinism-preserving.** Any parallelism (e.g., across instruments or across parameter sets) must produce results independent of scheduling. Parallelism is an optimization that may never change a result.

Determinism is verified, not assumed: the same backtest run twice must produce identical results, and this is a standing test (Section 12).

---

## 6. Event Flow and the Backtest Loop

The backtester is an **event-driven simulation** over a deterministic clock, consistent with the event-flow model in `01_SYSTEM_ARCHITECTURE.md`. The loop advances the clock through the historical timeline and, at each step, drives the pipeline and simulates the market's response.

```
  For each simulated instant K in the historical timeline (monotonic, calendar-valid):

    1. Clock advances to K
    2. Data becomes "known as of K"        (Data Engine, point-in-time)
    3. Feature Engine computes features     (using data ≤ K only)
    4. Strategy Engine emits signals/target (decision time = K)
    5. Portfolio Engine constructs target portfolio
    6. Risk Engine validates → approved / rejected   (unbypassable)
    7. Execution Engine generates orders from approved target
    8. Orders queued for EXECUTION time (next feasible opportunity, K' > K)

  At the execution opportunity K':
    9. Simulated Broker attempts fills      (cost, slippage, liquidity, lot/tick, circuits)
   10. Fills update simulated account/positions
   11. Result Capture records step outcomes (positions, cash, orders, fills, metrics inputs)
```

Deterministic ordering rules:

- **The clock is monotonic and calendar-valid.** It only visits valid trading instants defined by the Trading Calendar Service (doc 02) — no phantom bars on holidays.
- **Simultaneous events have a defined precedence.** When multiple events share an instant, a fixed, documented ordering (e.g., fills-before-decisions, or a defined per-instrument order) makes the outcome deterministic.
- **Causality is preserved.** An order can never fill before it is placed; a decision can never consume a fill that logically occurs after it. The decision/execution-time separation (Section 4.2) is realized here as the gap between step 8 and step 9.

The loop is the concrete mechanism that unifies the no-lookahead model (via `K`) and the determinism model (via ordering) into a single, auditable simulation.

### 6.1 Bar cadence vs. rebalance cadence (they are not the same)

A critical distinction the loop must not conflate: **the granularity at which the clock advances (bar cadence) is independent of how often strategies are actually invoked to produce new targets (rebalance/invocation cadence).**

- **Bar cadence** is how finely the Simulation Clock steps through time — daily in v1. The clock advances one valid trading instant at a time regardless of any strategy's schedule.
- **Rebalance cadence** is how often the pipeline (steps 3–8) is invoked to form a fresh target — which may be daily, weekly, monthly, on a signal, or event-triggered, and may differ per strategy.

The v1 fill convention (decide-on-close / fill-at-next-open, §13) fixes *how a decided order fills relative to a bar*; it does **not** imply daily rebalancing. A monthly strategy still advances daily bars (for mark-to-market, risk checks, and fill opportunities) but only *re-forms its target* on its scheduled rebalance instants. On non-rebalance bars, the existing target is simply held and marked.

**Ownership of the schedule.** The Backtesting Engine and Live Runtime merely *advance bars and dispatch events*; **the rebalance/invocation cadence is a policy owned by the portfolio layer** (see `05_PORTFOLIO_AND_RISK_ARCHITECTURE.md`) that decides, per strategy, on which instants the pipeline is invoked. Keeping cadence out of the engine preserves the engine's single responsibility (advance time honestly) and lets rebalance frequency be a researched hypothesis rather than a hardcoded loop property.

---

## 7. The Simulated Broker

The Simulated Broker is the backtest-mode implementation of the **Broker Layer contract** defined in `01_SYSTEM_ARCHITECTURE.md`. It exists so that the Execution Engine — and everything above it — cannot tell whether it is running a backtest, paper trading, or live trading. This is the mechanism that guarantees the execution path is exercised identically in research and production.

**Owns.**
- Order lifecycle simulation against the broker contract: acceptance, resting, partial and full fills, cancellation, rejection.
- Simulated account and position state, updated by fills.
- Application of the Cost/Slippage/Fill models to determine *whether*, *when*, and *at what price* an order fills.

**Guarantees.**
- Fills use only information available at execution time `K'` (no future prices).
- Behavior conforms to the same contract as the real broker adapter (verified by shared contract tests, per doc 01).
- Determinism: identical inputs produce identical fills.

**Never.** Fills at a decision-time price; peeks at future bars to decide a fill; diverges in contract shape from the real Broker Layer.

Because it mirrors the real contract, the **paper-trading mode is architecturally the same as backtesting** but driven by the live clock and live data — a property that makes paper trading a faithful dress rehearsal rather than a separate code path.

---

## 8. Cost, Slippage, and Fill Realism (Indian-Market Aware)

The constitution and blueprint place Indian-market specifics behind well-bounded components; the backtester's realism models are where those specifics affect simulated returns. Frictionless backtests are a primary source of false edges, so realistic frictions are a first-class concern.

The models (pluggable, so methodologies can evolve and be compared) account for:

- **Transaction costs.** Brokerage, exchange transaction charges, STT/CTT, stamp duty, GST, SEBI charges, and other statutory costs relevant to NSE cash equities/ETFs. Costs are modeled as configurable, versioned components so they can be updated as fee structures change and so a result records which cost model produced it. **The cost-model contract takes segment and holding-duration as explicit inputs**, because Indian charges are segment- and duration-dependent: delivery vs. intraday STT differ, and downstream tax treatment (LTCG vs. STCG) turns on holding period. Making these first-class inputs — rather than assuming a single flat rate — is what lets **Analytics (doc 11) compute tax-aware, holding-duration-aware total-return metrics** later. v1 (delivery-only daily) may exercise a narrow slice of this, but the contract is shaped so intraday and tax-aware analysis need no redesign.
- **Slippage.** The gap between the decision reference price (v1: the next-session open) and the achievable execution price. The **v1 default is a fixed-basis-points model (~5 bps baseline for liquid large-caps)** — deterministic and simple, so robustness stress-testing is trivial. A **volume/volatility-scaled model is designed-for as a fast-follow** behind the same contract, because the midcap/smallcap portion of the universe is where flat slippage most understates real cost. Slippage is never assumed zero.
- **Liquidity and fill feasibility.** An order larger than available liquidity may partially fill or not fill; the model reflects that instead of assuming infinite depth at the touch.
- **Lot and tick constraints.** Prices respect tick sizes and (for future derivatives) lot sizes; quantities are feasible, not fractional where fractions are impossible.
- **Circuit limits and halts.** Price bands and trading halts constrain whether a fill is possible at a given price on a given day — a real Indian-market constraint that a naive backtest ignores.
- **Surveillance segments (T2T / ASM / GSM).** NSE places flagged names into surveillance regimes that materially change execution feasibility: **Trade-to-Trade (T2T)** forbids intraday trading and mandates delivery-only, compulsory-settlement trades; **ASM/GSM** (Additional / Graded Surveillance Measures) impose constraints such as higher margins, price bands, periodic-call auctions, or trade restrictions. These regimes are common precisely in the **midcap/smallcap** portion of the v1 universe, so ignoring them would overstate tradability of exactly the names most likely to be flagged. The fill model consults the instrument's **point-in-time surveillance status** (carried in the instrument master, doc 02) and reflects the corresponding constraint (e.g., no intraday for T2T, restricted/blocked fills or auction-only for severe ASM/GSM grades) rather than assuming an ordinary continuous market.

Every realism model is **configurable and versioned**, and the specific configuration is captured in the backtest record (Section 10). This makes it possible to answer "was this edge robust to realistic costs, or an artifact of frictionless assumptions?" — one of the most important honesty questions in quant research.

Explicit non-goal: microstructure-level or latency-sensitive fill modeling. Algroww targets research on daily (and later intraday) strategies where these frictions matter at the level modeled above, consistent with the platform's research-velocity-over-latency philosophy.

---

## 9. Backtesting Modes and Validation Integration

The Backtesting Engine is a building block used by the Research Engine (doc 01) to run the validation stages of the research lifecycle. The engine itself provides the deterministic single-run primitive; higher-level validation *composes* runs.

- **Single-period historical backtest.** One deterministic replay over a chosen window — the primitive.
- **Walk-forward / out-of-sample.** The Research Engine orchestrates multiple engine runs over rolling train/test windows so that reported performance is genuinely out-of-sample. The backtester supplies the honest per-window replay; it does not itself decide the windowing policy.
- **Parameter sweeps and robustness.** Many runs across a parameter grid, each an independent deterministic backtest. The engine guarantees each run's integrity; the Research Engine and Experiment Manager own *accounting for multiple testing* (so the best-of-many is not naively reported as the expected result).
- **Multi-strategy / portfolio backtests.** Because the real Portfolio and Risk engines are in the loop, a backtest can run many strategies simultaneously and simulate their combined, risk-constrained portfolio — not just isolated single-strategy curves.

This division of labor matters: the **backtester is responsible for the honesty of a single run**; the **Research Engine is responsible for the honesty of the experimental design across runs**. Keeping these concerns separate prevents the engine from silently baking in a particular validation methodology.

---

## 10. Result Capture and Reproducibility

Every backtest terminates by producing a complete, immutable record, which the Experiment Manager (doc 01) persists into the ledger and knowledge base. This is where the reproducibility guarantee is honored on the backtesting side.

A backtest record captures **everything required to regenerate the result**:

- **Data provenance:** the exact data snapshot reference and as-of/knowledge-time bounds consumed (doc 02's versioning), so the identical historical view can be reconstructed even after later data corrections.
- **Code version:** the exact version of the engine, strategy, features, portfolio method, and risk rules used.
- **Configuration:** the full run configuration — universe, window, cost/slippage/fill model versions and parameters, decision/execution conventions.
- **Seeds:** every random seed injected, so stochastic elements reproduce exactly.
- **Outputs:** the resulting positions/cash timeline, orders and fills, and the raw inputs needed for Analytics to compute performance and risk metrics.

Properties:

- **Records are immutable.** A result is never edited; a re-run produces a new record. This preserves the audit trail and prevents silent revision.
- **Reproducibility is testable.** Given a record, regenerating the backtest must yield an identical result. This is a standing test and the ultimate check on the whole layer.
- **Failures are recorded too.** Per the constitution's knowledge-preservation principle, a strategy that backtests poorly produces a durable record so the dead end is never silently re-explored.

The Backtesting Engine computes and stores the *substrate* (positions, cash, orders, fills, and the inputs needed for metrics); **Analytics** (doc 01) owns turning that substrate into performance/risk/attribution metrics and reports. The engine deliberately does not own metric definitions, so metrics can evolve without touching the simulation core.

---

## 11. Error Handling: Fail Loudly in Research

Following the blueprint's rule, the backtester **fails loudly and halts** on any anomaly, because continuing past an inconsistency risks producing a plausible-but-wrong result — the worst outcome in research.

- **Data anomalies halt the run.** Missing expected data, an explicit data gap (doc 02), a point-in-time violation, or a failed universe resolution stops the backtest and surfaces the cause; it never silently fills with stale or interpolated values.
- **Contract violations are fatal.** If a strategy attempts something the contracts forbid (e.g., emitting an order for an instrument not in the as-of universe), the run halts.
- **Risk rejections are normal control flow, not errors.** A target rejected by the Risk Engine is an expected, recorded outcome (the simulated portfolio simply does not take the rejected position), distinct from a system error.
- **Infeasible fills are modeled, not ignored.** An order that cannot fill (illiquidity, circuit limit) results in a recorded non-fill or partial fill, not a silent assumed fill.
- **Everything is observable.** All anomalies are logged with full context (doc 01's logging flow) and tied to the run's record.

The guiding contrast with live mode: the backtester *halts on uncertainty* (a wrong research number is unacceptable), whereas the live Execution path *degrades safely and halts trading* on uncertainty (an uncontrolled action is unacceptable). Both refuse to proceed blindly; they differ in what "safe" means for their context.

---

## 12. Testing Strategy for the Backtesting Layer

Because this layer's defects are silent and expensive, it carries testing depth second only to the data layer. The invariants of Sections 4–5 are enforced as executable tests, not documentation.

- **No-lookahead property tests.** Generated scenarios assert that no strategy decision at `K` can be influenced by any fact with knowledge time > `K`, including through features and corporate actions. Deliberately-planted "future-peeking" attempts must fail.
- **Determinism tests.** The same backtest run twice (and on different machines) must produce byte-identical results; any divergence fails the build.
- **Decision/execution-separation tests.** Assert that orders decided on bar `t` cannot fill at bar `t`'s decision price — only at the next feasible opportunity.
- **Broker contract tests (shared).** The Simulated Broker must pass the same contract suite as the real broker adapter, guaranteeing behavioral parity at the boundary.
- **Cost/slippage/fill model tests.** Golden tests on fixtures verify that statutory costs, slippage, lot/tick, and circuit constraints are applied correctly and that a zero-cost configuration and a realistic configuration differ as expected.
- **Corporate-action & universe backtests.** On fixtures with known splits/bonuses and known index-membership changes, assert the simulated series and universe are correct as-of each date (survivorship-free).
- **Reproducibility tests.** Regenerating a backtest from its captured record yields an identical result.
- **Conservation invariants.** Cash and positions are conserved across every step (no value created or destroyed except through modeled fills and costs).

These tests *are* the enforcement mechanism for the three non-negotiable properties; they turn "we promise no lookahead" into "the build fails if lookahead is possible."

---

## 13. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- The backtester **drives the real core pipeline**; it never reimplements strategy/portfolio/risk logic.
- **Event-driven simulation over an injected, monotonic Simulation Clock**, with the as-of knowledge time bound to the clock.
- **Simulated Broker mirrors the real Broker Layer contract**, making paper trading the same path under a live clock.
- **Decision/execution time separation is mandatory.** The **v1 default fill convention is decide-on-close / fill-at-next-open** for daily bars: signals are computed from a day's closing data and orders fill at the *next* session's open. This is the most honest daily convention, it structurally enforces the decision/execution gap (an order decided on bar *t* can never fill at bar *t*'s price), and it mirrors real operation (end-of-day signal generation → next-session orders). The convention remains configurable for strategies that legitimately require another (e.g., open-only gap strategies).
- **Slippage is a pluggable, versioned model with a fixed-basis-points default.** v1 defaults to a **fixed-bps slippage (~5 bps baseline for liquid large-caps)**: buys fill above and sells fill below the reference price by the configured amount. Fixed-bps is chosen as the default because it is simple, deterministic, and makes robustness stress-testing trivial. Because the v1 universe deliberately includes midcaps and smallcaps — where flat slippage understates real cost — a **volume/volatility-scaled slippage model is designed-for as a fast-follow** behind the same contract. **Standing honesty practice:** promising strategies must be re-run at elevated slippage (e.g., 2–4× the baseline); an edge that disappears under higher slippage was living inside transaction costs and is not real.
- **Indian-market cost/slippage/fill realism is first-class, pluggable, and versioned.**
- **Result Capture records full provenance**; Analytics owns metric computation.

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **Volume/volatility-scaled slippage form** — the concrete functional form and parameters for the fast-follow scaled model (fixed-bps default is decided; the scaled model's shape is a build choice).
2. **Cost model parameterization** — how statutory charges are structured/configured and versioned as fee schedules change.
3. **Performance/scaling approach** for large parameter sweeps and broad universes (determinism-preserving parallelism), pursued only where it demonstrably bottlenecks research throughput.
4. **Intraday event-loop specifics** — deferred with intraday data itself (doc 02), designed-for but not built in v1.

---

## 14. How This Unblocks the Rest of the Platform

With the backtesting layer specified:

- **The Research Engine** can compose engine runs into walk-forward, out-of-sample, and sweep validations, owning experimental-design honesty on top of the engine's per-run honesty.
- **The Experiment Manager** receives complete, immutable, reproducible records, completing the reproducibility chain begun in doc 02.
- **Analytics** can compute performance/risk/attribution from the captured substrate without touching the simulation core.
- **Paper and live trading** inherit the exercised execution path for free, because the Simulated Broker and the real broker share one contract.

The recommended next design document is **`04_STRATEGY_AND_FEATURE_ARCHITECTURE.md`**, which defines the strategy and feature contracts that this engine drives — the point at which the researcher's hypotheses are actually expressed.

---

*End of `docs/03_BACKTESTING_ARCHITECTURE.md`. This document governs the backtesting and simulation layer and must remain consistent with `docs/00_PROJECT_SPEC.md`, `docs/01_SYSTEM_ARCHITECTURE.md`, and `docs/02_DATA_ARCHITECTURE.md`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their algorithms, models, and technologies from this design.*
