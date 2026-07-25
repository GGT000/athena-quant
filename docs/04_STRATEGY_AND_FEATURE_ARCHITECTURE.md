# Project Algroww — Strategy & Feature Architecture

> **Document ID:** `docs/04_STRATEGY_AND_FEATURE_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (feature & strategy layer)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02_DATA_ARCHITECTURE.md` (data layer), `docs/03_BACKTESTING_ARCHITECTURE.md` (backtesting)
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Feature Engine, Feature/Indicator contracts, Feature Registry, Strategy Engine, Strategy contract, Signal/Target semantics, ML model integration, Strategy lifecycle-as-code

This document specifies the **feature and strategy layer** — the point at which the researcher's ideas are actually expressed as code. It answers one question: **how does a researcher turn a market hypothesis into a testable, reusable, lookahead-free strategy without touching data, execution, or risk plumbing?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no algorithms. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Exists

Everything below this layer (data, backtesting) exists to serve one activity: **expressing and testing hypotheses about the market.** The feature and strategy layer is where that expression happens. If the data layer is the platform's memory and the backtesting engine is its laboratory, then features and strategies are the *language the researcher thinks in*.

The constitution frames a strategy as a **scientific hypothesis**. That framing dictates this layer's design goals:

- **A strategy should be cheap to write and impossible to write dishonestly.** The researcher expresses an idea; the platform guarantees the idea is tested without lookahead, on a survivorship-free universe, with realistic costs — automatically, because those guarantees live in the layers this one sits on top of.
- **Features must be reusable and composable.** The same indicators, factors, and transformations recur across many hypotheses. Rewriting them per strategy is both wasteful and a source of subtle inconsistency (two slightly different "20-day momentum" definitions silently producing different results).
- **Strategies must be independent and plural.** Many strategies coexist; each is a self-contained unit that knows nothing of the others, of the broker, or of how capital is allocated across them.
- **The layer must accommodate everything from a simple rule to an ML model.** A moving-average crossover and a gradient-boosted ranking model are both "strategies" behind the same contract; the architecture must not privilege one paradigm.

The central discipline: **a strategy expresses *intent*, never *action*.** It says "I want to be long these names in these proportions" or "here is my conviction score for each instrument." It does not place orders, size positions against total capital, check risk limits, or know which broker exists. That separation (from `01_SYSTEM_ARCHITECTURE.md`) is what makes strategies testable in isolation and portable between backtest, paper, and live without change.

---

## 2. Position in the Pipeline

This layer occupies the two stages between data and portfolio construction:

```
   Data Engine (doc 02, point-in-time)   Backtesting Engine (doc 03) / Live Runtime (doc 01 §4.13)
        │  as-of knowledge time K                     drives the pipeline per step
        ▼
   ┌───────────────────────────────────────────────────────────────────┐
   │  FEATURE ENGINE                                                     │
   │   consumes data (≤ K) → computes features/indicators/factors        │
   └───────────────────────────────┬───────────────────────────────────┘
                                    │ features (as-of K)
                                    ▼
   ┌───────────────────────────────────────────────────────────────────┐
   │  STRATEGY ENGINE                                                    │
   │   consumes features + clock → emits signals / target positions      │
   └───────────────────────────────┬───────────────────────────────────┘
                                    │ intent (signals / targets)
                                    ▼
   Portfolio Engine → Risk Engine → Execution → Broker   (downstream; docs 01/05)
```

Two properties inherited from the layers below, for free:

- **Lookahead-freedom.** Because the Feature Engine consumes data only through the Data Engine at the injected as-of time `K` (doc 02/03), no feature — and therefore no strategy decision — can incorporate future information. The strategy author does not have to be careful about this; the seam prevents it.
- **Research/production parity.** Because features and strategies depend only on the injected data/clock contracts, the identical strategy code runs under the simulated clock (backtest), the live clock with a paper broker (paper), and the live clock with the real broker (live). The strategy cannot tell which mode it is in.

---

## 3. Subsystem Boundaries Within This Layer

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Feature Engine** | Compute features/indicators/factors from Data Engine outputs, under point-in-time discipline; host the feature registry. | Fetch from data providers directly; make trading decisions; persist or interpret results. |
| **Feature (contract)** | Define what a single feature is: inputs, output, and its point-in-time guarantee. | Reach outside its declared inputs; read future data. |
| **Feature Registry** | Discoverable catalog of available features and their identities/versions. | Allow two different definitions to share one identity. |
| **Strategy Engine** | Host strategies; drive each strategy's evaluation per step from features + clock. | Talk to the broker/execution; construct cross-strategy portfolios; validate risk; compute its own features outside the Feature Engine. |
| **Strategy (contract)** | Define what a strategy is: consumes features/data + clock, emits signals or target positions. | Place orders; size against total capital; know other strategies or the broker. |
| **Model (contract)** | Define how an ML/statistical model plugs in as a strategy input or a strategy itself, with train/predict separated in time. | Train on data from after the prediction's knowledge time. |

The **Feature Engine and Strategy Engine are the only components here that the pipeline driver (Backtesting Engine in research, Live Runtime in paper/live) drives.** Individual features and strategies are pluggable implementations of contracts — this is the extensibility axis that lets the researcher (or an AI assistant) add ideas without touching the core.

---

## 4. The Feature Engine

### 4.1 Purpose
Compute the derived quantities strategies reason about — technical indicators, cross-sectional factors, statistical transforms, ML feature vectors — from the raw and adjusted series the Data Engine serves, under strict point-in-time discipline. Features are **inputs to decisions, not decisions.**

### 4.2 What a feature is (contract)
A feature is a pluggable unit that declares its inputs (which data series or other features it depends on) and produces an output series/value **as of the injected knowledge time `K`**. The contract's central guarantee: **a feature computed as-of `K` uses only information knowable by `K`.** Because inputs come exclusively through the Data Engine (which enforces point-in-time), and because features may only depend on declared inputs, lookahead cannot enter through a feature.

Features are of several natural kinds, all behind one contract:

- **Per-instrument time-series features** — e.g., a moving average, volatility estimate, momentum measure computed on one instrument's history.
- **Cross-sectional features** — e.g., a rank or z-score of an instrument relative to the universe on a given date. These require the *as-of universe* (doc 02) so the cross-section is survivorship-free.
- **Composite features** — features computed from other features, forming a dependency graph.

### 4.3 What the Feature Engine owns
- The feature contract and the guarantee of point-in-time computation.
- The **Feature Registry**: a discoverable, versioned catalog so a feature has a single canonical identity. This defeats the "two subtly different definitions of the same thing" problem — a named feature means exactly one computation.
- Resolution and evaluation of the **feature dependency graph** (a composite feature triggers computation of its inputs), with deterministic ordering.
- **Versioning of feature definitions**, so a recorded experiment can name the exact feature versions it used (feeding reproducibility, docs 02/03).

### 4.4 What it must never do
- Fetch data directly from providers — it consumes the Data Engine, inheriting point-in-time and corporate-action correctness.
- Make trading decisions — it produces inputs; the Strategy Engine decides.
- Persist or interpret results — computation only; storage belongs to the data/experiment layers.
- Assume a single feature library — multiple libraries coexist behind the contract (the constitution's "multiple feature libraries" requirement).

### 4.5 Why reuse and identity matter
A feature registry with versioned identities is not bureaucracy; it is a correctness and reproducibility mechanism. When "60-day momentum" is a single registered, versioned definition, every strategy that uses it gets the identical computation, results are comparable across strategies, and an experiment record can pin the exact version. Ad-hoc per-strategy indicator code reintroduces inconsistency and quietly breaks comparability — the opposite of a research platform's purpose.

---

## 5. The Strategy Engine

### 5.1 Purpose
Host strategies and evaluate each one per simulated/live step, turning features and the clock into **intent**. The Strategy Engine is the container and driver; the strategies are the pluggable hypotheses.

### 5.2 What a strategy is (contract)
A strategy is a pluggable unit that, given the features it declares it needs and the current clock instant `K`, emits **intent** for the instruments in its universe. It is a pure expression of "what I believe I should hold / how strongly I favor each instrument, given what is knowable at `K`." Crucially, a strategy:

- **Declares its feature dependencies and its universe** (which may itself be defined by index membership resolved as-of `K`, per doc 02).
- **Emits intent, not orders.** See Section 6 for signal vs. target semantics.
- **Carries a version** through its lifecycle-as-code, so a live or backtested result traces to the exact strategy artifact (docs 01/03).
- **Is deterministic given its inputs** (any randomness is injected and seeded, per doc 03), so its behavior is reproducible.

### 5.3 What the Strategy Engine owns
- The strategy contract and the strategy registry.
- Driving each strategy's evaluation per step, supplying the requested features (via the Feature Engine) and the injected clock.
- **Strategy versioning and identity**, so many versions/variants coexist and are individually traceable.
- Isolation between strategies: each evaluates independently and cannot observe or affect another.

### 5.4 What it must never do
- **Communicate with the broker or Execution Engine** — the hard rule from `01_SYSTEM_ARCHITECTURE.md`. A strategy emits intent and stops.
- **Construct cross-strategy portfolios or allocate capital** — that is the Portfolio Engine. A single strategy may express *relative* weights within its own sleeve, but combining strategies and sizing against total capital is downstream.
- **Validate risk** — the independent Risk Engine does that after portfolio construction.
- **Compute its own features outside the Feature Engine** — bypassing it would reintroduce lookahead and break comparability.
- **Assume it is the only strategy** — plurality is the default.

### 5.5 Why strategies are thin and downstream-ignorant
A strategy that placed its own orders or sized against total capital would be untestable in isolation, impossible to combine with other strategies, and would silently entangle "what to do" with "how much" and "how to act." By constraining a strategy to pure intent, Algroww makes it: unit-testable with fake features, composable in multi-strategy portfolios, and portable across execution modes without change. This is the single most important discipline of the layer.

---

## 6. Signal vs. Target Semantics

A strategy's "intent" must have precise, contract-defined meaning so the Portfolio Engine can consume it unambiguously. Algroww distinguishes two expression styles, both supported behind the strategy contract:

- **Signals (relative conviction).** The strategy emits a per-instrument conviction/score (e.g., a ranking, a factor exposure, a directional score). Signals express *relative* preference and do **not** specify position sizes. The Portfolio Engine converts signals into positions according to its construction method (equal-weight the top decile, weight proportional to score, etc.).
- **Target positions (relative weights).** The strategy emits desired *relative* weights for its own sleeve (e.g., 60% A, 40% B). This is a stronger statement than a signal but still **relative** — it is the strategy's internal allocation, not a claim on total portfolio capital.

The invariant that keeps the boundary clean: **a strategy never expresses intent in absolute capital or share terms.** It never says "buy 100 shares" or "deploy ₹50,000." Absolute sizing against real capital, netting across strategies, and constraint satisfaction are the Portfolio Engine's job (doc 01, and a later portfolio design document). This preserves the rule that strategies are capital-agnostic and composable.

Why support both styles: signals are the natural output of cross-sectional/factor and ML-ranking strategies (the majority of systematic equity research), while target weights suit strategies with an explicit internal allocation view. Supporting both behind one contract avoids forcing every hypothesis into one mold.

---

## 7. Machine-Learning Model Integration

The constitution requires support for **multiple machine-learning models**, and the blueprint places them behind a model contract in the Strategy Engine. ML is integrated so that it inherits all the honesty guarantees of the rest of the layer rather than becoming a backdoor for lookahead — the most common way ML backtests deceive.

### 7.1 The model contract
A model is a pluggable unit with a **strictly time-separated train and predict lifecycle**:

- **Training** consumes features/labels with knowledge time ≤ a training-as-of bound.
- **Prediction** produces outputs as of `K`, using only a model that was trained on information knowable by `K`.

The contract's central guarantee mirrors the feature guarantee: **a prediction at `K` may never depend on a model trained with data from after `K`.** This makes the most dangerous ML lookahead — training on the future and predicting the past — impossible to express, because the training-as-of bound is a first-class, enforced parameter, not a convention.

### 7.2 How models fit the pipeline
A model participates in one of two ways, both behind existing contracts:

- **As a feature source** — the model's prediction is a feature consumed by a (possibly simple) strategy. This keeps the strategy logic thin and the model reusable.
- **As a strategy** — the model *is* the strategy, emitting signals (typically a ranking/score) directly.

### 7.3 Training, retraining, and walk-forward
Model training is orchestrated as part of the research lifecycle (Research Engine, doc 01) and validated with walk-forward/out-of-sample discipline (doc 03): the model is trained on a window and evaluated only on subsequent, unseen data, then rolled forward. The Strategy/Feature layer supplies the *contract and enforcement of time-separation*; the *windowing policy* belongs to the Research Engine — the same division of labor established for backtests (doc 03 §9).

### 7.4 What ML integration must never do
- Train on data from after the prediction's knowledge time (enforced by the training-as-of bound).
- Bypass the Feature Engine for its inputs (features must remain point-in-time and versioned).
- Introduce uncontrolled nondeterminism (seeds are injected and recorded, per doc 03).
- Escape versioning — a trained model artifact is versioned so a result traces to the exact model (reproducibility).

---

## 8. Data Flow Through the Feature & Strategy Layer

Per step, driven by the Backtesting Engine (research) or Live Runtime (paper/live):

```
  Clock at K  (injected)
      │
      ▼
  Strategy declares: universe (as-of K) + required features
      │
      ▼
  Feature Engine:
     • resolve feature dependency graph (deterministic order)
     • for each feature, pull inputs from Data Engine at as-of K (point-in-time)
     • compute feature values as-of K   (composites from their inputs)
      │  features (as-of K), survivorship-free cross-sections
      ▼
  Strategy Engine:
     • evaluate strategy(features, K) → intent
     • intent = signals (scores) OR target weights (relative), never absolute capital
      │
      ▼
  Portfolio Engine (downstream) turns intent into sized, constrained target portfolio
```

Properties: everything is bound to `K`; features are computed once and reused across strategies that share them (via the registry); each strategy sees only its declared inputs; the output is pure relative intent handed downstream.

---

## 9. Extensibility: Adding Features, Strategies, and Models

This layer is the primary place the researcher's work accretes over years, so extensibility is paramount. Per the constitution's "extension by implementation, not modification":

- **A new indicator/factor** is a new implementation of the feature contract, registered with a versioned identity. Nothing in the core changes; every strategy can immediately use it.
- **A new strategy** is a new implementation of the strategy contract. It coexists with all others and is independently versioned and testable.
- **A new ML model** is a new implementation of the model contract, plugged in as a feature source or a strategy. Time-separation is enforced by the contract.
- **A new feature library** (an entire third-party or custom collection) sits behind the feature contract; multiple libraries coexist.

Because each extension is a contract implementation with contract tests, **AI assistants can safely generate new features, strategies, and models** against a known shape, with mechanical verification — the constitution's AI-integration principle applied concretely. The researcher reviews and the tests enforce correctness; nothing bypasses the guarantees.

The test of this layer's extensibility: *can a new hypothesis the original author never imagined be expressed and honestly tested without touching data, backtesting, portfolio, risk, or execution code?* The answer must be yes.

---

## 10. Error Handling: Fail Loudly in Research

Consistent with docs 01/03, this layer **fails loudly and halts** on anomalies, because a silently degraded feature or strategy produces a plausible-but-wrong result.

- **Missing/insufficient feature inputs halt the step.** If a feature's declared inputs are unavailable as-of `K` (e.g., an instrument lacks enough history for a 200-day average), that is surfaced explicitly — the feature yields a defined "insufficient data" state, never a silently fabricated or forward-filled value that would distort results.
- **Undeclared dependencies are contract violations.** A feature or strategy that attempts to read data/features it did not declare is a fatal error, not a silent success — this is how undeclared lookahead paths are caught.
- **A strategy referencing an out-of-universe instrument (as-of `K`) is an error.** Intent may only concern instruments live in the strategy's as-of universe.
- **Model time-separation violations are fatal.** An attempt to predict with a model trained beyond the prediction's knowledge time halts loudly.
- **Everything is observable.** Anomalies are logged with full context and tied to the run (doc 01 logging flow).

The "insufficient data" handling deserves emphasis: in Indian markets, newly listed names, thin history, and index-membership changes make partial-history situations routine. Treating them as an explicit, defined state (rather than fabricating values) is essential to honesty and is enforced by the feature contract.

---

## 11. Testing Strategy for the Feature & Strategy Layer

This layer's tests focus on the two things that make it trustworthy: **point-in-time correctness** and **isolation/determinism**.

- **Feature no-lookahead property tests.** Generated scenarios assert that a feature's value as-of `K` is unchanged by any data with knowledge time > `K`. Planted "future-peeking" definitions must fail.
- **Feature identity/version tests.** A registered feature's output is stable for a given version; changing the computation requires a new version (protects comparability and reproducibility).
- **Composite dependency tests.** Feature dependency graphs resolve deterministically and correctly; a composite equals the same value whether computed directly or via the graph.
- **Strategy isolation tests.** A strategy produces identical intent regardless of which other strategies run alongside it (no cross-contamination).
- **Strategy determinism tests.** Given identical features and clock, a strategy emits identical intent every time (seeds injected).
- **Intent-boundary tests.** Assert strategies never emit absolute-capital/share intent and never reference out-of-universe instruments.
- **Model time-separation tests.** Assert a prediction at `K` cannot depend on a model trained beyond `K`; planted leakage must fail.
- **Insufficient-data tests.** Partial-history instruments yield the defined insufficient-data state, never fabricated values.

These tests encode the layer's honesty guarantees as failing builds, consistent with the platform-wide testing philosophy.

---

## 12. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **Strategies express relative intent only** — signals (scores) or relative target weights — never absolute capital/shares. Absolute sizing is the Portfolio Engine's job.
- **Features are computed only through the Feature Engine**, versioned and registered with canonical identity, consuming the Data Engine at as-of `K`.
- **ML models plug in behind a model contract** with enforced train/predict time-separation, as a feature source or as a strategy.
- **Strategies are thin, isolated, versioned, downstream-ignorant** units; many coexist.
- **Insufficient/partial data is an explicit defined state**, never fabricated.
- **The layer inherits lookahead-freedom and research/production parity** from docs 02/03 by depending only on injected data/clock contracts.

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **Concrete v1 feature set** — which initial indicators/factors ship first (e.g., momentum, volatility, moving averages, cross-sectional ranks) and their exact definitions/versions.
2. **Feature computation/caching strategy** — how shared features are materialized/cached across strategies for research velocity (a performance concern behind the contract).
3. **Model retraining cadence** — how often walk-forward retraining runs (coordinated with the Research Engine, doc 08). *Where* trained models are stored is resolved: a dedicated, versioned **model-artifact store** referenced by ledger run records (doc 09 §8.2); this item covers only the cadence.
4. **Signal→position conversion** is **owned by the Portfolio Engine's construction methods** and specified in `05_PORTFOLIO_AND_RISK_ARCHITECTURE.md` §4.2/§6 (not an open item of this layer). The strategy layer's responsibility ends at emitting relative intent (§6); this reference records the seam. The *default* construction method is a build-phase choice tracked in doc 05.
5. **Universe-definition ergonomics** — how a strategy conveniently declares an index-membership-based universe (resolved as-of `K` per doc 02).

---

## 13. How This Unblocks the Rest of the Platform

With the feature and strategy layer specified:

- **The Portfolio Engine** can be designed against a precise, capital-agnostic intent contract (signals / relative targets), knowing exactly what it consumes.
- **The Backtesting Engine (doc 03)** has concrete Feature/Strategy contracts to drive per step, completing the research loop from data to result.
- **The Research Engine** can orchestrate walk-forward model training and multi-strategy validation on top of these contracts.
- **AI assistants** can generate new features, strategies, and models against stable, test-guarded contracts — the researcher's ideas become cheap to express and impossible to test dishonestly.

The recommended next design document is **`05_PORTFOLIO_AND_RISK_ARCHITECTURE.md`**, which defines how relative intent from many strategies becomes a sized, constrained, risk-validated target portfolio — the stage immediately downstream of this layer.

---

*End of `docs/04_STRATEGY_AND_FEATURE_ARCHITECTURE.md`. This document governs the feature and strategy layer and must remain consistent with `docs/00_PROJECT_SPEC.md`, `docs/01_SYSTEM_ARCHITECTURE.md`, `docs/02_DATA_ARCHITECTURE.md`, and `docs/03_BACKTESTING_ARCHITECTURE.md`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their concrete features, strategies, models, and technologies from this design.*
