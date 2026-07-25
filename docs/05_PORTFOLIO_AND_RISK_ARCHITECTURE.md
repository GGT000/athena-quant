# Project Algroww — Portfolio & Risk Architecture

> **Document ID:** `docs/05_PORTFOLIO_AND_RISK_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (portfolio construction & risk)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02_DATA_ARCHITECTURE.md` (data), `docs/03_BACKTESTING_ARCHITECTURE.md` (backtesting), `docs/04_STRATEGY_AND_FEATURE_ARCHITECTURE.md` (feature & strategy)
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Portfolio Engine, portfolio-construction/optimizer contracts, capital allocation across strategies, Risk Engine, risk-rule contracts, risk verdict, position sizing, kill-switch

This document specifies the **portfolio construction and risk layer** — the stage that turns the relative intent of many strategies into a single, sized, constrained, risk-validated target portfolio ready for execution. It answers one question: **how does Algroww decide how much to actually hold, and how does it guarantee that no target reaches the market without passing an independent risk gate?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no algorithms. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Exists

The feature/strategy layer (doc 04) deliberately stops at **relative intent** — scores or relative weights, never absolute capital. Something must translate that intent into concrete holdings against real money, reconcile the possibly-conflicting intent of many strategies, respect constraints, and — above all — refuse to let anything dangerous reach the market. That is this layer.

It has two distinct responsibilities, deliberately kept as **two separate subsystems**:

- **Portfolio Engine** — *constructs* a target: it combines strategy intent, allocates capital across strategies, sizes positions against total capital, and satisfies portfolio-level constraints. It answers "what do we want to hold, and how much?"
- **Risk Engine** — *validates* a target: it independently checks the proposed target against risk policy and returns an approve/reject verdict, and it holds the kill-switch. It answers "is this allowed?"

These are separate because **construction and validation are different concerns with different failure modes**, and conflating them is dangerous. A portfolio method optimizes for return/objective; a risk gate protects capital. If the same component did both, an aggressive construction change could silently weaken risk protection. Keeping the Risk Engine independent and unbypassable (the hard rule from `01_SYSTEM_ARCHITECTURE.md`) means risk policy cannot be quietly eroded by changes to how portfolios are built.

The layer treats **capital allocation across strategies as a first-class research question**, not an afterthought. With many coexisting strategies (doc 04), *how much to give each* is itself a hypothesis worth testing — so the Portfolio Engine supports pluggable allocation and construction methods, exactly as the constitution requires ("multiple portfolio construction methods").

---

## 2. Position in the Pipeline

```
   Strategy Engine (doc 04)  →  relative intent (signals / relative target weights)
        │   (many strategies, each capital-agnostic)
        ▼
   ┌────────────────────────────────────────────────────────────────┐
   │  PORTFOLIO ENGINE                                                │
   │   • allocate capital across strategies                           │
   │   • convert signals/relative weights → absolute target positions │
   │   • satisfy portfolio-level constraints                          │
   └───────────────────────────────┬────────────────────────────────┘
                                    │ proposed target portfolio (absolute)
                                    ▼
   ┌────────────────────────────────────────────────────────────────┐
   │  RISK ENGINE  (independent, unbypassable)                        │
   │   • validate target against risk policy → APPROVE / REJECT       │
   │   • hold and evaluate kill-switch conditions                     │
   └───────────────────────────────┬────────────────────────────────┘
              approved target       │        rejected (recorded, not executed)
                                    ▼
   Execution Engine → Broker (docs 01/06)   ← only approved targets proceed
```

Inherited properties, consistent with the rest of the platform:

- **Same core in research and live.** The Portfolio and Risk engines are part of the shared core that the Backtesting Engine drives (doc 03) and that live trading drives — identical code, only the injected data/clock/broker differ. A multi-strategy backtest therefore exercises the *real* portfolio and risk logic, not a simplified stand-in.
- **Nothing bypasses Risk.** In every mode — backtest, paper, live — a target becomes orders only after the Risk Engine approves it. This placement between construction and execution is non-negotiable.

---

## 3. Subsystem Boundaries Within This Layer

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Portfolio Engine** | Combine strategy intent, allocate capital across strategies, size absolute positions, satisfy portfolio constraints. | Compute features/indicators; evaluate strategy logic; place orders; perform the final risk validation. |
| **Portfolio Construction (contract)** | Define a pluggable method that maps intent + capital + constraints → proposed target portfolio. | Read future data; assume a single strategy. |
| **Capital Allocation (contract)** | Define how total capital is divided across strategies (a first-class, pluggable policy). | Assume a fixed single-strategy allocation. |
| **Risk Engine** | Independently validate a proposed target against risk policy; issue the binding verdict; own the kill-switch. | Depend on strategy/portfolio internals; be bypassed; place orders. |
| **Risk Rule (contract)** | Define a single pluggable risk check (exposure, concentration, drawdown, sizing limit, etc.). | Silently pass on uncertainty; use information unavailable as-of the decision. |

The **Portfolio Engine proposes; the Risk Engine disposes.** Their strict separation and the Risk Engine's independence are the defining structural facts of this layer.

---

## 4. The Portfolio Engine

### 4.1 Purpose
Turn the relative, capital-agnostic intent of one or many strategies into a **proposed absolute target portfolio** — concrete desired holdings expressed against total available capital — subject to portfolio-level constraints. It is where "I favor these names" becomes "hold this much of each."

### 4.2 Two composable decisions
Portfolio construction naturally decomposes into two pluggable decisions, kept distinct so each can be researched independently:

- **Capital allocation across strategies.** Given many strategies, how is total capital divided among them? This is a first-class, pluggable policy (equal allocation, volatility-parity across strategies, performance-weighted, fixed-weight, etc.). Because Algroww is explicitly multi-strategy, *how much each strategy gets* is itself a hypothesis to test — so it is a contract, not a constant.
- **Within-allocation construction.** Given a strategy's intent and its slice of capital, how are absolute positions formed? Signals become positions per a construction method (e.g., equal-weight the selected names, weight proportional to score); relative target weights are scaled to the allocated capital. This too is pluggable ("multiple portfolio construction methods").

Combining across strategies, the Portfolio Engine also **nets overlapping positions** (two strategies both wanting the same instrument) into a single coherent target, so the proposed portfolio is internally consistent.

### 4.3 Constraints
The Portfolio Engine satisfies **portfolio-level construction constraints** that shape the desired target — for example position/weight caps, investable-universe restrictions, long-only vs. long/short, cash buffers, and turnover/rebalance considerations. These are *construction* constraints (what a well-formed target looks like), distinct from *risk* limits (what is permitted), which the Risk Engine owns. The distinction matters: construction constraints are part of the strategy/portfolio design; risk limits are an independent protective gate that must not be assumed satisfied just because construction ran.

### 4.4 What it owns
- The portfolio-construction and capital-allocation contracts and their registries (many methods coexist).
- Combining and netting multi-strategy intent into one proposed target.
- Absolute position sizing against total capital.
- Application of construction constraints.

### 4.5 What it must never do
- **Compute features or indicators** (doc 04's Feature Engine owns that; the hard rule from `01`).
- **Evaluate strategy logic** — it consumes strategy *outputs* (intent), never re-derives them.
- **Place orders** — it proposes a target; Execution acts, and only after Risk.
- **Perform the final risk validation** — it may apply construction constraints, but the authoritative risk verdict belongs to the independent Risk Engine. A target from the Portfolio Engine is *proposed*, never *approved*.

### 4.6 Why allocation is a first-class contract
Hardcoding "one strategy, all capital" or "split evenly" would violate the constitution's no-singularity rule and would waste the platform's multi-strategy capability. Making capital allocation a pluggable, testable policy lets the researcher ask genuinely important questions — does risk-parity allocation across strategies beat equal weight? should capital follow recent performance? — and validate the answers through the same honest backtesting pipeline as any other hypothesis.

---

## 5. The Risk Engine

### 5.1 Purpose
Be the **independent, unbypassable gate** between a proposed target and the market. It validates every proposed target against risk policy and returns a binding **approve/reject verdict**, and it owns the kill-switch that can halt trading entirely. It is the last line of defense for capital.

### 5.2 Independence is the design
The Risk Engine's defining property is **independence**: it depends on no strategy's internals and no portfolio method's internals. It validates *outputs* (a proposed target, plus observable account/market state as-of `K`) against *policy*. This independence is deliberate and structural — it means a change to how strategies think or how portfolios are built **cannot** weaken risk protection, because risk policy lives in a separate subsystem that those changes do not touch. The constitution and blueprint make this non-negotiable: nothing reaches execution without Risk's approval, and Risk cannot be bypassed.

### 5.3 What a risk rule is (contract)
A risk rule is a pluggable check that, given the proposed target and the relevant state as-of `K`, returns a pass/fail (with reason). Representative rules (concrete set is a build choice):

- **Exposure limits** — gross/net exposure caps.
- **Concentration limits** — per-instrument, per-sector, or per-strategy caps.
- **Drawdown controls** — reduce or halt on breaching drawdown thresholds.
- **Position-sizing limits** — maximum size per position relative to capital or liquidity.
- **Kill-switch conditions** — conditions that trip a full trading halt.

Rules are **composed into the verdict**: a target is approved only if it satisfies all active rules; any failure rejects it (or triggers a defined reduction), with the reason recorded.

### 5.4 The verdict and rejection semantics
- **Approve** — the target passes all rules and proceeds to Execution.
- **Reject** — the target fails one or more rules. Rejection is **normal, expected control flow, not an error** (consistent with docs 01/03): the recorded outcome is simply that the rejected target is not executed (in backtest, the simulated portfolio does not take the position; in live, no order is placed). The reason is always recorded for analysis.

This framing — rejection as first-class outcome rather than exception — matters because risk rejections are *data*: a strategy that is frequently risk-rejected is telling the researcher something important, and the knowledge base (doc 01) captures it.

### 5.5 The kill-switch
The Risk Engine owns the **kill-switch**: a mechanism to immediately halt trading when a severe condition is detected (by a risk rule or by a signal from Monitoring, doc 01). Consistent with the constitution's "fail safe, not open," tripping the kill-switch stops *action* (no new orders) and alerts — a missed opportunity is acceptable; an uncontrolled action is not. The kill-switch is evaluated in the same gate path so it cannot be bypassed.

**Trip and reset semantics (minimum defined behavior).** A half-designed kill-switch is dangerous, so the following are fixed by design even though concrete thresholds are a build choice:

- **Reset is human-only.** Tripping is automatic; *resuming* live trading after a trip requires an explicit human action. Per the constitution's security philosophy, no automated process — and no AI assistant — may re-enable execution. This prevents an automatic reset from re-entering the very condition that tripped the switch.
- **Research continues; only execution halts.** A kill-switch trip stops *live/paper order placement* only. Research — backtesting, validation, analysis — is unaffected, because the switch protects *capital*, not *computation*. (Indeed, diagnosing why the switch tripped usually *requires* research to continue.)
- **Open positions are held, not force-liquidated, by default.** A trip halts *new* action; it does not itself dump existing positions (a panic liquidation can be worse than a controlled hold). What to do with open positions during a halt — hold (default), reduce, or flatten — is an explicit, human-directed decision, and any de-risking still flows through the normal Risk-approved Execution path, never as an uncontrolled bypass.
- **The trip and its reason are recorded** (doc 01 logging/ledger), so every halt is auditable and analyzable.

These are shared, authoritative semantics; doc 06 §11 (execution's kill-switch obedience) defers to this subsection rather than redefining reset behavior.

### 5.6 What it must never do
- **Depend on strategy or portfolio internals** — it validates their outputs against policy.
- **Be bypassed** — no path from construction to execution may skip it.
- **Place orders** — it can *forbid* action or *halt* action; it never *takes* action.
- **Silently pass on uncertainty** — if a rule cannot be evaluated (e.g., missing state), it fails safe rather than approving by default.

---

## 6. Research vs. Live Risk Posture

The Risk Engine runs in the shared core, so the *same* rules apply in backtest and live — but the *consequence* of the surrounding context differs, mirroring the platform-wide "fail loudly in research, fail safe in execution" principle:

- **In backtest (doc 03):** risk validation shapes the *simulated* portfolio — rejected targets simply aren't taken, and the frequency/reasons of rejection become part of the honest result. This lets the researcher see, before any capital, how often and why a strategy would hit risk limits.
- **In live/paper:** risk validation gates *real/simulated-real* orders, and the kill-switch protects live capital. On uncertainty the engine fails safe (halts/alerts) rather than approving.

Because the rules are identical code in both, a strategy's live risk behavior is faithfully previewed in research — another expression of research/production parity. The gates are not a live-only bolt-on; they are exercised from the first backtest.

---

## 7. Data Flow Through the Portfolio & Risk Layer

Per step, driven by the Backtesting Engine (research) or Live Runtime (paper/live), immediately downstream of the strategy layer (doc 04):

```
  Relative intent from N strategies (signals / relative weights), as-of K
      │
      ▼
  PORTFOLIO ENGINE:
     • capital allocation policy → capital slice per strategy
     • construction method → absolute positions per strategy slice
     • net/combine across strategies → single proposed target
     • apply construction constraints (caps, long-only, cash buffer, turnover)
      │  proposed absolute target portfolio
      ▼
  RISK ENGINE:
     • evaluate all active risk rules against target + state (as-of K)
     • kill-switch check
      │
      ├── APPROVE → target proceeds to Execution Engine (docs 01/06)
      └── REJECT  → recorded outcome; not executed (normal control flow)
```

Properties: everything is bound to as-of `K` (no future information enters sizing or risk checks); the Portfolio Engine only ever *proposes*; the Risk Engine's verdict is binding and unbypassable; both approve and reject outcomes are recorded for the experiment ledger.

---

## 8. Extensibility

Per the constitution's "extension by implementation, not modification," each axis of growth here is a contract:

- **New portfolio-construction method** — a new implementation of the construction contract; coexists with others and is testable through the normal backtest pipeline.
- **New capital-allocation policy** — a new implementation of the allocation contract; lets "how to divide capital across strategies" be researched as a hypothesis.
- **New risk rule** — a new implementation of the risk-rule contract; it applies at every gate automatically (research and live) without touching the engine.
- **New constraint type** — added behind the construction-constraint mechanism.

Because these are contracts with contract tests, **AI assistants can propose new allocation policies, construction methods, and risk rules** against stable shapes with mechanical verification — the researcher reviews and tests enforce correctness. Adding any of them never modifies the core, and never weakens the independence of the risk gate.

---

## 9. Error Handling

Following the platform-wide posture:

- **Risk rejection is not an error.** It is a first-class, recorded outcome (Section 5.4).
- **Un-evaluable risk rules fail safe.** If a rule cannot be assessed (missing account/market state), it fails rather than approving by default — the Risk Engine never approves on uncertainty.
- **Infeasible construction halts loudly in research.** If the Portfolio Engine cannot form a valid target (e.g., constraints are mutually unsatisfiable), that surfaces explicitly rather than emitting a malformed target.
- **Kill-switch trips are loud and safe.** A tripped kill-switch halts action and alerts (docs 01 logging/monitoring); it never silently continues.
- **Everything is observable and recorded.** Verdicts, rejection reasons, and kill-switch events are logged with context and captured in the experiment record.

---

## 10. Testing Strategy for the Portfolio & Risk Layer

Because this layer sits directly in front of capital, its guarantees are enforced as tests:

- **Unbypassable-risk tests.** Assert that no path from a proposed target to execution exists that skips the Risk Engine, in every mode.
- **Independence tests.** Assert the Risk verdict depends only on the target + as-of state and policy — not on strategy/portfolio internals (changing a construction method does not change a verdict for an identical target).
- **Fail-safe tests.** Assert that an un-evaluable rule rejects/halts rather than approves.
- **Allocation & construction tests.** Fixture-based tests that capital allocation and position sizing produce the expected absolute target from known relative intent, including multi-strategy netting.
- **Constraint tests.** Construction constraints (caps, long-only, cash buffer) are respected; unsatisfiable constraints halt loudly.
- **Rejection-as-control-flow tests.** A rejected target results in no position/order and a recorded reason, not an exception.
- **Kill-switch tests.** Trip conditions halt action and alert; the switch cannot be bypassed.
- **Determinism tests.** Given identical intent and state, the proposed target and the verdict are identical every time (consistent with doc 03).

These encode the layer's defining invariants — construction/validation separation, risk independence, unbypassability, fail-safe — as failing builds.

---

## 11. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **Construction and validation are separate subsystems.** The Portfolio Engine *proposes*; the Risk Engine *disposes*.
- **The Risk Engine is independent and unbypassable**, holds the binding verdict, and owns the kill-switch.
- **Capital allocation across strategies is a first-class, pluggable contract** — a hypothesis to be tested, not a constant.
- **Portfolio construction and risk rules are pluggable and versioned**; many coexist.
- **Construction constraints (design) are distinct from risk limits (protection).**
- **Risk rejection is normal, recorded control flow**, not an error; un-evaluable rules fail safe.
- **The same portfolio/risk core runs in backtest, paper, and live** (research/production parity).

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **v1 capital-allocation default** across strategies (e.g., equal-weight vs. volatility-parity) — the contract allows any; the default is a build choice.
2. **v1 construction method default** (e.g., equal-weight selected names vs. score-proportional).
3. **Concrete v1 risk-rule set and thresholds** (exposure/concentration/drawdown/sizing limits) and their default values.
4. **Kill-switch trigger conditions** — the concrete conditions/thresholds that trip the switch (the *reset/resume semantics* are resolved in §5.5: human-only reset, research continues, open positions held by default).
5. **Rebalance/invocation cadence & turnover policy** — this layer **owns the per-strategy rebalance cadence** (how often the pipeline is invoked to re-form a target), which is deliberately decoupled from the engine's bar cadence (see `03_BACKTESTING_ARCHITECTURE.md` §6.1). Open for the build phase: the concrete default cadence(s) and how turnover cost is balanced against signal freshness (interacts with doc 03 cost models). The *contract* that cadence is a portfolio-layer policy is resolved; the *default values* are a build choice.
6. **Long/short and leverage scope for v1** — whether v1 is long-only (likely, given equity/ETF focus) with short/leverage designed-for.

---

## 12. How This Unblocks the Rest of the Platform

With the portfolio and risk layer specified:

- **The Execution Engine (docs 01/06)** receives a precise, risk-approved target contract to translate into orders — and can rely on the guarantee that anything it receives has passed risk.
- **The Backtesting Engine (doc 03)** can run true multi-strategy, risk-constrained simulations using the real portfolio/risk core, not a simplification.
- **The Research Engine (doc 01)** can treat capital allocation and risk policy as testable hypotheses through the same honest pipeline.
- **Monitoring (doc 01)** has a defined kill-switch to signal and risk verdicts to surveil in live trading.

The recommended next design document is **`06_EXECUTION_AND_BROKER_ARCHITECTURE.md`**, which defines how an approved target becomes real orders through the broker-agnostic Execution and Broker layers (with the Simulated Broker from doc 03 and the Upstox adapter as the first live implementation).

---

*End of `docs/05_PORTFOLIO_AND_RISK_ARCHITECTURE.md`. This document governs the portfolio-construction and risk layer and must remain consistent with `docs/00`–`04`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their concrete methods, rules, thresholds, and technologies from this design.*
