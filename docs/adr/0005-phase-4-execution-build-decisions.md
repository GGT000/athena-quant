# ADR-0005: Phase 4 execution build decisions

- **Status:** Accepted
- **Date:** 2026-07-18
- **Deciders:** Project owner
- **Related:** `06_EXECUTION_AND_BROKER_ARCHITECTURE.md` §4–§7, §11 (open build items); `05_PORTFOLIO_AND_RISK_ARCHITECTURE.md` §5.5 (kill-switch); `03_BACKTESTING_ARCHITECTURE.md` §4.2 (fill convention); `01_SYSTEM_ARCHITECTURE.md` §4.13 (Live Runtime); ADR-0001 (contract-before-adapter)

## Context

Phase 4 builds paper and controlled live execution. Doc 06 §11 fixes the *invariants* (thin strategy-ignorant Execution Engine, broker-neutral minimal contract, target-vs-actual diff, reconciliation, fail-safe posture, kill-switch obedience, contract-before-adapter) but explicitly **defers five build-phase choices** — v1 order types, Upstox specifics, reconciliation cadence/tolerance, retry/halt policy, and partial-fill/day-boundary policy — with the constraint that resolving them must *not* alter the contracts or invariants above.

Two further design questions arise the moment code is written and are hard to reverse once adapters and drivers depend on them:

1. **Is there one execution path across all modes, or one per mode?** Doc 06 §2/§4.4 require the *same* code to fill against the Simulated Broker in a backtest and place live orders against Upstox. Yet the Phase-1/3 Backtesting Engine currently diffs a target against a *driver-held* position dict inline (`_drive`/`_route`), while doc 06 §4.2 mandates diffing against *broker-reported actual* positions. If the live path grows its own diff, the two paths drift — the exact class of divergence the Phase-3 review flagged (single- vs multi-strategy must be a wiring decision, not a second code path).
2. **What is a paper broker, concretely?** Doc 06 §5.3 calls it "architecturally the same path as backtest under a live clock" — but that leaves open whether it is a distinct adapter or a re-parameterised Simulated Broker.

These need to be settled *before* the Execution Engine, paper broker, and Live Runtime are written, because every subsequent adapter and driver is shaped by them.

## Decision

We resolve the following for Phase 4 v1. None of these alters a doc-06 contract or invariant; they are the concrete realisation of the deferred items.

- **One shared execution path across all modes.** The target-vs-actual diff, order emission, reconciliation, kill-switch obedience, and fail-safe handling live **once**, in a first-class `ExecutionEngine` (execution ring). Both the Backtesting Engine and the Live Runtime route through it. The Backtesting Engine is refactored so its inline routing delegates to the same `ExecutionEngine` — the backtest is exercised through the live execution code from the first run, making paper/live a faithful dress rehearsal rather than a parallel implementation.
- **The broker is the source of truth for positions in every mode.** The broker contract gains a `positions()` query; the Simulated Broker tracks its own position book from the fills it generates. The Execution Engine diffs the approved target against `broker.positions()` (doc 06 §4.2/§6), so reconciliation is real in live and trivially exact in backtest through the *same* path.
- **v1 order type is a plain market order that realises the target** (doc 06 §11 item 1), consistent with the decide-on-close / fill-at-next-open convention (doc 03 §4.2). Limit/GTT/CO/BO are **adapter-only capabilities**, declared via a capability flag (ADR-0001), never assumed by the Execution Engine.
- **Reconciliation runs every rebalance tick** (doc 06 §11 item 3): before emitting orders the Execution Engine reads broker-reported actual positions and diffs against them; a material intended-vs-actual mismatch is a **loud event** (logged, sent to Monitoring), never a silent overwrite.
- **Retry/halt policy: no blind retry** (doc 06 §11 item 4). A broker/technical failure, lost connectivity, or ambiguous order state halts new action and alerts; the engine never retries into an uncontrolled state and never assumes a fill. Recovery is by reconciling against broker truth on the next tick, not by resubmitting speculatively.
- **The kill-switch halts order placement independently of the risk gate.** Although the Risk Engine already rejects targets when tripped (doc 05 §5.5), the Execution Engine *also* refuses to place orders when the switch is tripped — it "does not get a vote" (doc 06 §7). It depends on a read-only kill-switch **state** port (foundation), not on the Risk Engine's concrete switch, keeping the execution ring free of an upward dependency.
- **The paper broker is a first-class adapter** that fills against live/real-time data under a live clock, committing no real capital — the same execution path as backtest with a live data edge and wall clock, per doc 06 §5.3.
- **Partial-fill/day-boundary policy (doc 06 §11 item 5) is realised by the diff itself.** Because execution always diffs the target against *actual* positions, an unfilled or partially-filled portion is simply re-attempted on the next tick's diff — no separate carry-over ledger. A v1 order still unfilled when a run ends is surfaced (`unfilled()`), never silently dropped.

## Alternatives considered

- **A separate live-only Execution Engine, leaving the backtest routing inline.** Rejected: it recreates the target-vs-actual diff in two places, so a fix or invariant added to one silently misses the other — precisely the drift the Phase-3 review warned against. A single shared path is the only way "the Simulated Broker faithfully predicts live behaviour" (doc 06 §5.4) stays true.
- **Keep the driver as the source of truth for positions and pass them into execution.** Rejected: it contradicts doc 06 §4.2/§6 (diff against broker-reported *actual* state) and makes reconciliation a live-only bolt-on that the backtest never exercises.
- **A richer v1 order type (limit/bracket) exposed by the contract.** Rejected: it would shape the neutral contract around one broker's capability set (ADR-0001) and force the Simulated Broker to model semantics it does not need. Richer types remain declared adapter capabilities.
- **Automatic retry on transient broker failure.** Rejected: it violates the fail-safe posture (doc 06 §7) — a blind retry can double an order or act on an unknown state. Reconciling against broker truth on the next tick is the safe recovery.

## Consequences

- **Easier:** research trusts live, because the backtest runs the *same* execution code; adding a broker is a contract implementation + capability declaration; reconciliation and kill-switch obedience are tested once and hold in every mode.
- **Harder / obligations:** the Backtesting Engine's routing must be refactored onto the shared Execution Engine without changing any existing backtest result (determinism/equity preserved — pinned by the full suite); the Simulated Broker must track positions as a source of truth; the read-only kill-switch state port must be added to the foundation so the execution ring stays acyclic; richer order types cannot be assumed by the core and must be surfaced as declared adapter capabilities.
