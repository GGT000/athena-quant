# ADR-0001: The broker contract precedes the Upstox adapter

- **Status:** Accepted
- **Date:** 2026-07-04
- **Deciders:** Project owner
- **Related:** `06_EXECUTION_AND_BROKER_ARCHITECTURE.md` §5, §11; `01_SYSTEM_ARCHITECTURE.md` §8 (Interface Philosophy)

## Context

Algroww must remain **broker-independent**: the Execution Engine and everything above it talk only to a broker-agnostic contract, and specific brokers are interchangeable adapters (`06` §5). Upstox is the intended first live broker.

There is a subtle, high-consequence sequencing risk: if the Upstox **adapter is written before the broker contract is fixed**, the contract will be silently shaped by Upstox's capability set — its GTT / Cover-Order / Bracket-Order semantics, its auth flow, its rate limits. This is vendor lock-in *through the interface*: a form of coupling that no amount of later adapter-swapping can undo, because the abstraction itself would have been molded to one vendor. It would only surface — painfully — when a second broker is attempted.

## Decision

**We will define the broker contract and its shared contract-test suite before implementing the Upstox adapter.** The contract will require exactly a **minimal set of broker-neutral primitives** — submit / modify / cancel order, order status + fills, account + position state — plus a neutral error taxonomy. Anything richer that a specific broker offers (e.g., Upstox GTT/CO/BO) is an **adapter-only capability, declared via a capability/feature-flag** on the adapter, and is never assumed by the core.

This decision must be honored **before Phase 4** (paper & controlled live execution), when the first real adapter is built.

## Alternatives considered

- **Write the Upstox adapter first, extract a contract later.** Rejected: the extracted contract would inevitably encode Upstox assumptions, defeating broker independence and only revealing the damage when a second broker is added.
- **Make the contract maximal (superset of all known broker features).** Rejected: a fat contract forces every adapter (including the Simulated Broker) to implement or stub features it does not need, and still cannot anticipate future brokers. A minimal contract + declared adapter capabilities is more robust.

## Consequences

- **Easier:** adding future brokers (each implements the same minimal contract + declares extras); trusting that the Simulated Broker faithfully predicts live behavior at the contract boundary; keeping the Execution Engine thin and vendor-agnostic.
- **Harder / obligations:** richer Upstox features cannot be assumed by the core and must be surfaced as explicit, feature-flagged adapter capabilities; the contract and its contract-test suite are a prerequisite deliverable before any adapter work in Phase 4.
