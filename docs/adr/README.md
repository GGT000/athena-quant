# Architecture Decision Records (ADRs)

> **Location:** `docs/adr/`
> **Referenced by:** `00_PROJECT_SPEC.md` §15 (Documentation Standards), `06_EXECUTION_AND_BROKER_ARCHITECTURE.md` §11

An **Architecture Decision Record (ADR)** captures a single significant, hard-to-reverse decision: the context, the decision, the alternatives considered, and the consequences. Per the constitution (`00` §15), significant decisions are recorded as **dated, immutable** records so the evolution of the architecture is auditable and future readers (human or AI) understand *why* a path was taken — which is what makes it safe to change later.

## When to write an ADR

Write one when a decision is **significant and hard to reverse**, for example: choosing a storage technology, fixing a public contract's shape, selecting the DI mechanism, adopting a data provider or broker, or setting a policy that many subsystems depend on. Many entries in each design document's *"Decisions Resolved"* sections are ADR candidates and should be backfilled as ADRs before Phase 0 ends.

Routine, easily-reversible choices do **not** need an ADR.

## Format

Each ADR is a file named `NNNN-short-kebab-title.md` (zero-padded sequential number). Use this template:

```
# ADR-NNNN: <title>

- **Status:** Proposed | Accepted | Superseded by ADR-XXXX | Deprecated
- **Date:** YYYY-MM-DD
- **Deciders:** <who>
- **Related:** <docs / ADRs / issues>

## Context
What forces are at play? What problem or constraint prompts a decision?

## Decision
The decision, stated in the active voice ("We will …").

## Alternatives considered
The options weighed and why they were not chosen.

## Consequences
What becomes easier and harder as a result. Follow-on obligations.
```

## Rules

- **ADRs are immutable once Accepted.** To change a decision, write a *new* ADR that supersedes the old one (and mark the old one `Superseded by ADR-XXXX`). Never rewrite history.
- **Numbering is sequential and permanent.** A number, once used, is never reused.
- **ADRs are consistent with the numbered design docs.** Where an ADR and a design doc conflict, resolve it explicitly (usually by updating the doc and/or superseding the ADR); they must not silently diverge.

## Index

- [ADR-0001](0001-broker-contract-precedes-upstox-adapter.md) — The broker contract is defined and contract-tested before the first (Upstox) adapter.
- [ADR-0002](0002-toolchain-uv-python312-ruff-mypy-pytest.md) — Toolchain: uv, Python 3.12, ruff, mypy (strict), pytest.
- [ADR-0003](0003-dependency-injection-hand-wired-composition-root.md) — Dependency injection via a hand-wired composition root (no framework).
- [ADR-0004](0004-configuration-file-format-toml.md) — Configuration file format: TOML via the standard-library `tomllib`.
- [ADR-0005](0005-phase-4-execution-build-decisions.md) — Phase 4 execution build decisions: one shared Execution Engine across all modes, broker-reported positions as source of truth, v1 market orders, per-tick reconciliation, no blind retry.
- [ADR-0006](0006-phase-4-5-operational-binding.md) — Phase 4.5 operational binding: an injectable stdlib HTTP-client seam in the foundation, a concrete (but unverified-against-live-API) Upstox transport behind it, a REST daily-bar live data feed satisfying the point-in-time MarketDataPort, and a SessionRunner that owns cadence above the tick.
