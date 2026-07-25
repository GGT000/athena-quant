# Project Algroww — Execution & Broker Architecture

> **Document ID:** `docs/06_EXECUTION_AND_BROKER_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (execution & broker)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02`–`05` (data, backtesting, feature/strategy, portfolio/risk)
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Execution Engine, order generation & lifecycle, execution modes, Broker Layer, broker-agnostic contract, Simulated/Paper/Live broker adapters, Upstox adapter, account/position reconciliation

This document specifies the **execution and broker layer** — the stage that turns a risk-approved target portfolio into concrete orders and routes them to a broker. It answers one question: **how does Algroww act on a decision safely, identically across backtest/paper/live, without any upstream subsystem knowing which broker exists?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no algorithms. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Exists (and Why It Is Deliberately Small)

Execution is the point where research becomes action. It is also, per the constitution, **the smallest and least architecturally central part of Algroww**: the platform optimizes for research velocity, not execution latency, so this layer is engineered for **correctness, robustness, and broker-independence** — never for speed.

Its job is narrow and it is defined as much by what it must *not* do as by what it does. Everything upstream has already decided *what* to hold (Portfolio Engine) and confirmed it is *allowed* (Risk Engine). This layer only answers: **given an approved target, what orders realize it, and how are they safely routed and tracked?**

Two subsystems, cleanly separated (per `01_SYSTEM_ARCHITECTURE.md`):

- **Execution Engine** — translates an approved target into orders and manages their lifecycle, in a mode-aware way (backtest → simulated broker; paper → paper broker; live → real broker). It is the bridge from intent-made-concrete to action.
- **Broker Layer** — a broker-agnostic contract with interchangeable adapters. The Simulated Broker (doc 03) and future real brokers (Upstox first) all satisfy the same contract.

The layer is small on purpose. A large, clever execution layer would be a liability: it would accumulate broker-specific logic, tempt strategy/sizing concerns to leak downward, and enlarge the blast radius of the one part of the system that can move real money. Algroww keeps it thin, isolated, and heavily guarded.

---

## 2. Position in the Pipeline

```
   Risk Engine (doc 05)  →  APPROVED target portfolio (absolute, allowed)
        │   (rejected targets never arrive here)
        ▼
   ┌────────────────────────────────────────────────────────────────┐
   │  EXECUTION ENGINE  (mode-aware: backtest | paper | live)         │
   │   • diff approved target vs. current positions → required orders │
   │   • manage order lifecycle (place / modify / cancel / track)     │
   │   • reconcile intended vs. actual positions                      │
   └───────────────────────────────┬────────────────────────────────┘
                                    │ orders (via broker-agnostic contract)
                                    ▼
   ┌────────────────────────────────────────────────────────────────┐
   │  BROKER LAYER  (broker-agnostic contract)                        │
   │   ┌──────────────┐  ┌──────────────┐  ┌──────────────────────┐   │
   │   │ Simulated    │  │ Paper broker │  │ Live broker (Upstox, │   │
   │   │ broker (bt)  │  │              │  │ future brokers)      │   │
   │   └──────────────┘  └──────────────┘  └──────────────────────┘   │
   └───────────────────────────────┬────────────────────────────────┘
                                    │ fills, account/position state
                                    ▼
   Analytics · Experiment Manager · Monitoring (doc 01)
```

Inherited, non-negotiable properties:

- **Only approved targets arrive.** The Risk Engine sits immediately upstream and is unbypassable (doc 05); the Execution Engine never receives an unapproved target and never re-does risk.
- **The pipeline that produces those targets is driven by the Live Runtime (doc 01 §4.13) in paper/live**, the production mirror of the Backtesting Engine. The Live Runtime invokes Feature → Strategy → Portfolio → Risk on the rebalance cadence and passes approved targets here; the Execution Engine is *not* the pipeline sequencer — it owns only order generation and lifecycle downstream of an approved target.
- **Mode is an injected wiring choice, not branching logic.** Which broker adapter is wired in (simulated/paper/live) is decided at the composition root (doc 01). The Execution Engine's own logic does not branch on mode; it talks to *a* broker through one contract.
- **The Simulated Broker shares the contract.** Because backtest (doc 03), paper, and live all speak the same broker contract, the execution path is exercised identically from the very first backtest. Paper trading is a faithful dress rehearsal, not a separate code path.

---

## 3. Subsystem Boundaries Within This Layer

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Execution Engine** | Diff approved target vs. current positions into orders; manage order lifecycle; reconcile intended vs. actual. | Know strategy logic; compute features/signals/risk; re-validate or override risk; talk to a specific broker API directly. |
| **Broker Layer (contract)** | Define the broker-agnostic contract: order place/modify/cancel, fills, account/position state, error semantics. | Make trading decisions; leak broker-specific detail upward. |
| **Broker Adapter** | Implement the contract for one broker (Simulated, Paper, Upstox, future). | Be referenced by any subsystem except through the contract; assume it is the only broker. |
| **Reconciliation** | Keep Algroww's view of positions/cash consistent with the broker's reported truth. | Silently mask discrepancies; assume intended == actual. |

The **Execution Engine talks only to the Broker Layer contract**, never to a broker API. All broker-specific knowledge stops inside adapters — the mechanism that makes "multiple brokers" real.

---

## 4. The Execution Engine

### 4.1 Purpose
Translate a risk-approved target portfolio into the concrete orders that move current holdings toward that target, and manage those orders' lifecycle to completion, in whatever mode is wired in.

### 4.2 Target-to-orders (the diff)
The Execution Engine computes the **difference between the approved target and current actual positions**, and emits the orders required to close that gap. It works from *actual* positions (as reported by the broker via reconciliation), not assumed positions — so it self-corrects toward the target even if a prior order partially filled or was rejected. This "target vs. actual diff" framing (rather than "fire a fixed order list") is what makes execution robust to real-world partial fills and interruptions.

### 4.3 Order lifecycle management
The Execution Engine owns the lifecycle of the orders it emits, expressed entirely through the broker contract: placing, tracking acknowledgements and fills (full and partial), modifying or cancelling as needed, and recognizing terminal states (filled, cancelled, rejected). It does this identically regardless of which adapter is behind the contract.

### 4.4 Mode-awareness without branching
The Execution Engine is *mode-aware* only in the sense that it is wired to a particular broker adapter at startup. Its logic does not contain `if backtest / if live` branches; it simply drives the broker contract. This is the concrete realization of research/production parity for the execution path: the same code that fills against the Simulated Broker in a backtest places live orders against Upstox, with only the injected adapter and clock differing.

### 4.5 What it owns
- Order generation from an approved target (the diff against actual positions).
- Order lifecycle management via the broker contract.
- Triggering reconciliation of intended vs. actual positions.

### 4.6 What it must never do
- **Know strategy logic** — the hard rule from `01`. It acts on an approved target and has no idea *why* those holdings were chosen.
- **Compute features, signals, sizing, or risk** — all decided upstream.
- **Re-validate or override the risk verdict** — an approved target is executed as approved; execution is not a second opinion on risk. (It *may* refuse to act on a safety/technical failure — see Section 7 — but it never *relaxes* risk.)
- **Talk to a specific broker API** — only through the Broker Layer contract.
- **Assume a single broker or mode.**

---

## 5. The Broker Layer

### 5.1 Purpose
Provide one **broker-agnostic contract** for everything Algroww needs from a broker — order routing, fills, and account/position state — with interchangeable adapters behind it. This is the port that keeps every upstream subsystem ignorant of which broker exists, satisfying the constitution's broker-independence requirement.

### 5.2 The contract
The broker contract defines, in broker-neutral terms: submitting an order, modifying/cancelling an order, receiving order status and fills, and querying account and position state. It also defines a **neutral error taxonomy** so that upstream code sees Algroww error types, never a specific broker's error codes. The contract expresses *what* Algroww needs, never *how* a given broker provides it — so the contract is stable while adapters vary.

### 5.3 Adapters
Every broker is an adapter satisfying the contract:

- **Simulated Broker (doc 03)** — the backtest-mode adapter; simulates fills via the cost/slippage/fill models. It is a first-class adapter, not a mock, and it shares the contract with live brokers.
- **Paper broker** — routes against live/real-time data but does not commit real capital; architecturally the same path as backtest under a live clock.
- **Live broker (Upstox first)** — the first real-money adapter. All Upstox-specific detail — authentication, order semantics, rate limits, WebSocket/state peculiarities, error translation — is confined here. **Upstox OAuth tokens expire daily**, so this adapter owns a scheduled **pre-market token refresh** (coordinated with the secrets mechanism, doc 09 §5.4); the Live Runtime must confirm a valid, fresh token before it begins ticking a live session, and a failed refresh is a fail-safe halt (no trading on a stale/absent token) rather than a silent retry into an unauthenticated state.
- **Future brokers** — added as new adapters; nothing upstream changes.

**Operational coupling caveat.** In v1 the live *broker* (this layer) and the live *data* provider (doc 02 §2) are **both Upstox**. Their contracts are independent and either can be swapped without touching the core, but operationally the two live edges share one vendor and one point of failure — an Upstox outage degrades live data and execution together. This coupling is disclosed, not engineered away; a broker-independent fallback data path is designed-for as a later-phase resilience concern.

### 5.4 Contract tests guarantee interchangeability
Per docs 01/03, all adapters must pass a **shared broker contract test suite**. This is what makes swapping or adding a broker safe: every adapter behaves identically at the boundary, so the Simulated Broker's behavior in research faithfully predicts the live adapter's behavior at the contract level. Behavioral parity at the seam is the guarantee that lets research trust live.

### 5.5 What the Broker Layer must never do
- **Make trading decisions** — it routes and reports; it never decides.
- **Leak broker-specific detail upward** — adapters translate everything into contract terms and the neutral error taxonomy.
- **Be referenced directly** by any subsystem except through the contract (only the Execution Engine consumes it).

---

## 6. Reconciliation: Intended vs. Actual

A core robustness concern unique to execution: **Algroww's belief about its positions can diverge from the broker's reported truth.** Orders partially fill, get rejected, or fill at different prices; live state can drift from intent. Reconciliation is the discipline of continuously aligning Algroww's view with the broker's authoritative account/position state.

- **The broker is the source of truth for actual holdings.** Algroww reconciles its intended positions against what the broker reports and drives subsequent execution from *actual* state (Section 4.2).
- **Discrepancies are surfaced, never masked.** A material mismatch between intended and actual is a loud event (logged, sent to Monitoring), not a silent overwrite.
- **In backtest, reconciliation is trivially exact** (the Simulated Broker's reported state is authoritative and deterministic), so the same reconciliation path runs in all modes without special-casing.

Reconciliation is why the target-vs-actual diff (Section 4.2) is the right execution model: it makes the system self-correcting toward the approved target in the presence of real-world imperfection.

---

## 7. Error Handling: Fail Safe in Execution

Execution is the one place that can move real capital, so it follows the constitution's **"fail safe, not open"** posture: on uncertainty or error, it stops taking action and alerts rather than proceeding into uncontrolled behavior.

- **On broker/technical failure, halt action.** A failed order submission, lost connectivity, or ambiguous order state causes the Execution Engine to stop initiating new action and raise an alert — it never blindly retries into an uncontrolled state or assumes success.
- **Ambiguity resolves toward safety.** If it is unclear whether an order filled, the engine treats the state as unknown and reconciles against the broker's truth before acting further — it never assumes a fill.
- **The kill-switch halts execution immediately.** When the Risk Engine/Monitoring (docs 01/05) trip the kill-switch, the Execution Engine stops placing orders. Execution obeys the halt; it does not get a vote. **Reset is human-only and open positions are held by default** — the authoritative trip/reset semantics are defined in `05_PORTFOLIO_AND_RISK_ARCHITECTURE.md` §5.5; this layer defers to them rather than redefining them. Any de-risking of open positions during a halt still flows through the normal Risk-approved path, never an uncontrolled bypass.
- **Errors are typed and translated at the adapter boundary.** Broker/transport failures become Algroww's neutral error taxonomy; the Execution Engine reasons in neutral terms.
- **Everything is observable and recorded.** Order events, fills, failures, discrepancies, and halts are logged with context (doc 01) and fed to Monitoring and the Experiment Manager.

The contrast with research (docs 03/04) is deliberate: the backtester *halts on uncertainty* to avoid a wrong number; the live Execution path *halts action on uncertainty* to avoid an uncontrolled trade. Both refuse to proceed blindly.

---

## 8. Security and the Execution Surface

Because this layer is the only one that can commit real capital, it carries the platform's tightest security posture (per the constitution's security philosophy):

- **Minimized, isolated surface.** The components that can place real orders (the live adapter) are minimized and isolated, so the blast radius of a bug or compromise is contained.
- **Credentials never in code.** Broker credentials (e.g., Upstox) are supplied through secure external mechanisms and never committed — confined to the live adapter's secure configuration.
- **Least privilege.** Only the Execution Engine consumes the broker contract; nothing else gets order-placing authority. AI assistants get no unsupervised execution authority (constitution).
- **Auditability.** Every capital-affecting action is logged in an auditable way.
- **Gated authority.** Live execution is reached only through the research lifecycle's promotion gates (docs 00/01); execution capability is not enabled by default.

---

## 9. Extensibility

Per "extension by implementation, not modification":

- **A new broker** is a new adapter satisfying the contract and passing the shared contract tests. Execution and everything upstream are untouched. This is how the platform grows beyond Upstox without redesign.
- **A new execution mode** is a wiring choice at the composition root (which adapter + which clock), not new branching in the Execution Engine.
- **New order types/semantics** are added within the broker contract (versioned per doc 01) as the platform's needs grow (e.g., for future derivatives), with adapters implementing what their broker supports and declaring what they do not.

Because adapters are contract implementations with contract tests, a new broker can be added and verified against a known shape — and, within guardrails, AI assistants can scaffold adapters, with the contract tests enforcing behavioral parity.

---

## 10. Testing Strategy for the Execution & Broker Layer

- **Shared broker contract tests.** Every adapter (Simulated, Paper, Upstox, future) must pass the identical suite — the guarantee of interchangeability and research↔live parity at the boundary.
- **Target-to-orders diff tests.** From known target + known actual positions, assert the correct minimal orders are generated, including after partial fills and rejections.
- **Lifecycle tests.** Orders progress correctly through place/modify/cancel/fill/reject terminal states via the contract.
- **Reconciliation tests.** Intended-vs-actual divergence is detected, surfaced, and drives self-correcting execution; discrepancies are never silently masked.
- **Fail-safe tests.** Broker/connectivity failures and ambiguous states halt action and alert; no blind retry; no assumed fills.
- **Kill-switch obedience tests.** A tripped kill-switch stops order placement immediately.
- **No-strategy-knowledge tests.** Assert the Execution Engine operates purely from an approved target with no access to strategy/feature/signal internals.
- **Determinism (backtest) tests.** Against the Simulated Broker, identical inputs produce identical order/fill sequences (consistent with doc 03).

These encode the layer's defining invariants — broker-agnosticism, no strategy knowledge, unbypassable-risk obedience, fail-safe, and self-correcting reconciliation — as failing builds.

---

## 11. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **Execution Engine and Broker Layer are separate**; Execution talks only to the broker-agnostic contract.
- **Execution is thin and strategy-ignorant**; it acts on an approved target and never re-does or overrides risk.
- **Target-vs-actual diff** is the execution model, driven from broker-reported actual state; **reconciliation** keeps views aligned.
- **All modes share one broker contract**; Simulated Broker (doc 03) is a first-class adapter, making paper a faithful dress rehearsal.
- **Upstox is the first live adapter**; broker-specific detail is confined to adapters.
- **Fail-safe execution posture**; the Risk/Monitoring **kill-switch halts execution**, which execution obeys (reset semantics per doc 05 §5.5: human-only reset, open positions held by default).
- **Tight security posture** on the capital-affecting surface; credentials secured, authority gated and least-privilege.
- **The broker contract is defined *before* the first (Upstox) adapter** (see below), to prevent vendor lock-in through the interface.

**Contract-before-adapter (mandatory sequencing, prevents interface lock-in).** The broker contract must be specified and its shared contract tests written **before** the Upstox adapter is implemented. If the adapter comes first, the contract will be silently shaped by Upstox's capability set (GTT/Cover-Order/Bracket-Order, its auth semantics, its rate limits) — a subtle form of vendor lock-in *through the interface* that no amount of later adapter-swapping can undo. The rule: **the contract requires exactly a minimal set of broker-neutral primitives** (submit / modify / cancel / status+fills / account+positions); anything richer that a specific broker offers is an **adapter-only capability, declared via a capability/feature-flag** on the adapter, never assumed by the core. This is to be captured as an **Architecture Decision Record before Phase 4** (per doc 00's ADR practice).

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **v1 order types** exposed by the contract (e.g., market vs. limit) and the default used to realize targets, coordinated with the fill convention (doc 03) — constrained to the minimal broker-neutral primitive set above.
2. **Upstox adapter specifics** — auth flow, order/WebSocket semantics, rate limits, error mapping, and which richer Upstox capabilities (GTT/CO/BO) are exposed as declared adapter-only capabilities (confined to the adapter).
3. **Reconciliation cadence and tolerance** — how often and how tightly intended vs. actual is checked in live mode.
4. **Retry/halt policy details** — concrete conditions distinguishing a safe retry from a fail-safe halt.
5. **Partial-fill/day-boundary policy** — how unfilled portions of a target are treated across sessions (interacts with rebalance policy, doc 05).

---

## 12. How This Completes the Platform Loop

With the execution and broker layer specified, the full pipeline defined across docs 02–06 is closed end to end:

```
  Data (02) → Features & Strategies (04) → Portfolio & Risk (05) → Execution & Broker (06)
        ▲                                                                    │
        │                          Backtesting (03) drives all of the above  │
        └──────────────── Analytics / Experiment Manager / Knowledge Base ◀──┘  (01)
```

- **Research is fully expressible and honestly testable** from data to simulated fills, using the real execution path via the Simulated Broker.
- **Promotion to paper and live** reuses the identical path with different injected adapters/clock — the research/production parity promised by the constitution.
- **The capital-affecting surface is small, isolated, fail-safe, and gated**, consistent with the platform's priorities.

The subsystems above this pipeline are specified in the completed sibling documents: **`07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md`** (the immutable experiment ledger and compounding knowledge base — how every run, including live episodes, becomes permanent and reproducible), **`08_RESEARCH_LIFECYCLE_ARCHITECTURE.md`** (the Research Engine and gated scientific lifecycle), **`09_PLATFORM_SERVICES_ARCHITECTURE.md`** (the cross-cutting foundation — configuration, logging, monitoring, infrastructure, database), and **`10_AI_INTEGRATION_ARCHITECTURE.md`** (the bounded AI research-collaborator surface). Together with docs 02–06 they define Algroww end to end.

---

*End of `docs/06_EXECUTION_AND_BROKER_ARCHITECTURE.md`. This document governs the execution and broker layer and must remain consistent with `docs/00`–`05`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their concrete order types, adapters, policies, and technologies from this design.*
