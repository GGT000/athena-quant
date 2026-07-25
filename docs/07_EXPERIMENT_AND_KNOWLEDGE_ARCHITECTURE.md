# Project Algroww — Experiment & Knowledge Architecture

> **Document ID:** `docs/07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (experiment ledger & knowledge base)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02`–`06` (data, backtesting, feature/strategy, portfolio/risk, execution)
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Experiment Manager, experiment ledger, run records & provenance, reproducibility mechanism, knowledge base, hypothesis registry, observations/failures capture, querying & comparison

This document specifies the **experiment and knowledge layer** — the subsystem that makes Algroww a *research operating system* rather than a backtesting pipeline. It answers one question: **how does every run, result, observation, and failure become a permanent, reproducible, queryable part of a body of knowledge that compounds over years?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, no schemas with column types, and no algorithms — those belong to the implementation phase that descends from this document. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Is the Point of Algroww

The constitution states that Algroww's value is not any single strategy but the **growing, permanent, queryable body of validated and invalidated knowledge** about the market. That claim — "research compounds" — is made real *here*, or it is not made real at all. Every other subsystem produces or acts on results; this layer is what turns those results into durable, retrievable, trustworthy knowledge.

Without this layer, a solo researcher's work decays in the ways the problem statement describes: insights live in memory and scattered notebooks, dead ends are re-explored months later, promising ideas are forgotten, and no result can be trusted because none can be reproduced. This subsystem exists to defeat all of that. It has two tightly-related responsibilities:

- **The Experiment Ledger** — an immutable, append-only record of *every* run (backtest, validation, sweep, and live episode) with the *full context needed to reproduce it*. This is the reproducibility backbone of the entire platform.
- **The Knowledge Base** — the queryable, cumulative memory of *hypotheses, results, observations, failures, and deployed strategies*, built on top of the ledger, that lets the researcher (and AI assistants) ask "what do we know?" and "have we tried this before?" and get an honest answer.

The distinction matters: the **ledger is raw, immutable fact** ("this exact run, with these exact inputs, produced this exact result"); the **knowledge base is curated, connected meaning** ("this family of momentum hypotheses failed out-of-sample for this reason; this one survived"). The ledger is the source of truth; the knowledge base is the understanding built from it.

---

## 2. Position in the Architecture

This layer sits in the **Research & Knowledge ring** (doc 01) — the outermost ring, depended upon by nothing below it, recording the output of everything.

```
   Backtesting Engine (03) / Live Runtime (01)     Research Engine (08, orchestration)
        │  every run emits a complete record             │  registers hypotheses, gates
        ▼                                                 ▼
   ┌──────────────────────────────────────────────────────────────────┐
   │  EXPERIMENT MANAGER                                                │
   │   ┌────────────────────────┐      ┌────────────────────────────┐  │
   │   │ Experiment Ledger      │─────▶│ Knowledge Base             │  │
   │   │ (immutable run records)│      │ (hypotheses, results,      │  │
   │   │  full provenance       │      │  observations, failures,   │  │
   │   └────────────┬───────────┘      │  deployed strategies)      │  │
   │                │                  └─────────────┬──────────────┘  │
   └────────────────┼──────────────────────────────┼──────────────────┘
                    │ persists via                  │ queried by
                    ▼                               ▼
   Database Layer (01, storage contracts)   Researcher · Analytics (01) · AI assistants (10)
```

Key relationships, all consistent with the blueprint:

- **It records; it does not compute or decide.** The Experiment Manager never runs a backtest, computes a metric, or promotes a strategy. The Backtesting Engine and Live Runtime *produce* records; Analytics *computes metrics from* them; the Research Engine *decides* using them. This layer is the durable memory between all of them.
- **It persists through the Database Layer's storage contracts.** The ledger and knowledge base are logical stores; their physical technology sits behind the storage interfaces (doc 01), so the choice is swappable and never leaks upward.
- **It is the join point for reproducibility.** Docs 02 and 03 promised that data snapshots, code versions, config, and seeds would be recorded "by the Experiment Manager." This document defines what that record *is* and guarantees.
- **It is AI's memory.** Per the constitution and doc 10, AI assistants reason over the knowledge base rather than a single conversation; this layer is what gives AI (and the researcher) access to the full history of the project.

---

## 3. Subsystem Boundaries Within This Layer

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Experiment Manager** | Orchestrate capture of run records and curation into knowledge; expose querying/comparison. | Run experiments; compute metrics; make promotion decisions; mutate records. |
| **Experiment Ledger** | Immutable, append-only store of every run with full reproducible provenance. | Alter or delete a published record; omit any input required for reproduction. |
| **Run Record (contract)** | Define the complete, self-describing content of one run (inputs, provenance, outputs). | Reference inputs by mutable/unversioned handles; be partially populated silently. |
| **Knowledge Base** | Curated, queryable layer of hypotheses, results, observations, failures, deployed strategies, and their relationships. | Contradict the ledger; become the source of truth (it is derived/curated on top of it). |
| **Hypothesis Registry** | The record of every research idea *as a hypothesis*, its status, and its lineage. | Allow a strategy to be tested/promoted without a registered hypothesis. |

The **Experiment Manager is the only writer of the ledger**, and the ledger is **append-only**. Everything else reads.

---

## 4. The Experiment Ledger

### 4.1 Purpose
Be the immutable, append-only record of *every* run Algroww ever performs — the single source of truth from which any result can be reproduced and against which any claim can be checked.

### 4.2 What counts as an "experiment"
An experiment is *any execution of the pipeline that produces a result worth remembering*: a single-period backtest, a walk-forward validation, a parameter sweep (each run within it is a record, grouped under the sweep), a paper-trading episode, and a live-trading episode. Live trading is recorded exactly like research (docs 01/06) — a live day is an experiment whose "result" is the realized behavior, so the same reproducibility and comparison machinery applies to production.

### 4.3 The Run Record (contract)
Every run produces a **Run Record** capturing everything required to regenerate the result and to understand it later. The record is *self-describing* — it does not depend on external mutable state to be interpreted. Its content (described, not schematized):

- **Identity & lineage:** a unique run id; the hypothesis it belongs to (Section 6); the parent sweep/validation it is part of, if any.
- **Data provenance:** the exact data snapshot reference and the event-time range and as-of knowledge-time bound consumed (docs 02/03), so the identical historical view is reconstructable even after later data corrections.
- **Code provenance:** the exact versions of the engine, strategy, features, portfolio method, risk rules, and cost/slippage models used (versioned per docs 01/03/04/05). For ML strategies, the reference to the exact trained-model artifact in the model-artifact store (doc 09 §8.2).
- **Configuration:** the full run configuration — universe, window, rebalance cadence, cost/slippage/fill model versions and parameters, decision/execution conventions.
- **Seeds:** every injected random seed, so stochastic elements reproduce exactly (doc 03).
- **Outputs (substrate):** the result substrate produced by the run — positions/cash timeline, orders, fills, risk verdicts/rejections — i.e., the raw material Analytics needs, *not* computed metrics (metric definitions evolve; the substrate is fact). Metrics are computed on top of this substrate by Analytics, whose **metric definitions are themselves versioned** — every computed/reported metric records the Analytics metric version that produced it (doc 11 §5) — so a Sharpe computed under metrics v2 is always distinguishable from one under v1, and any past run can be re-analyzed under a new metric version without re-execution.
- **Environment fingerprint:** enough of the execution environment (dependency versions, platform) to explain any determinism-relevant differences.
- **Record schema version:** the version of the Run Record schema itself. Every ledger entry carries a schema version so that when the record's structure evolves (fields added in year 3), historical records remain interpretable and comparable — schema evolution never orphans old records or breaks reproducibility of past runs.

### 4.4 Invariants
- **Immutable & append-only.** A published record is never edited or deleted. A re-run produces a *new* record; a correction is a *new* record that references what it supersedes. This preserves the audit trail and makes history trustworthy.
- **Complete or rejected.** A record that lacks any input required for reproduction is invalid — the Experiment Manager rejects a partial record loudly rather than storing a non-reproducible one (fail-loudly, doc 01).
- **Provenance by versioned reference.** Every input is referenced by a *versioned* handle (data snapshot version, code version), never by a mutable "latest" pointer, so the reference cannot silently drift.
- **Failures are recorded too.** A poor or failed run is a first-class record. Per the constitution's knowledge-preservation principle, dead ends must be durable so they are never silently re-explored.

### 4.5 What it must never do
- Run experiments (the engines run; it records).
- Compute metrics (Analytics does).
- Mutate or delete records.
- Store results whose inputs are unversioned or incomplete.

---

## 5. The Reproducibility Mechanism

Reproducibility is the constitution's hardest requirement, and this is where it is operationally guaranteed on the results side (the data side is guaranteed by doc 02's bitemporal store). The mechanism is simple to state and strict to enforce:

**A recorded result is reproducible if, and only if, re-executing the pipeline from the record's referenced inputs yields an identical result.**

- **Everything that affects a result is in the record.** Data snapshot, code versions, configuration, and seeds together fully determine a deterministic run (doc 03). Because the record captures all of them by versioned reference, the run can be regenerated.
- **The data side survives corrections.** Because the data store is bitemporal and append-only (doc 02), a snapshot reference reconstructs the exact historical view the run saw, even after later data corrections arrive. The ledger relies on this guarantee rather than duplicating data.
- **Reproducibility is testable and tested.** "Regenerate from record → identical result" is a standing test (doc 03 §12). The ledger's job is to make that regeneration *possible* by never losing an input.
- **A non-reproducible result is treated as not having happened.** If a result cannot be regenerated from its record, that is a defect of the highest severity — it means an input escaped capture, and the capture gap is fixed before trusting further results.

This is the concrete redemption of the promise made throughout docs 02–06 that results are "recorded by the Experiment Manager with full reproducible context." This document is where that context is defined and its completeness made an invariant.

---

## 6. The Hypothesis Registry

The constitution frames every strategy as a **scientific hypothesis**. The Hypothesis Registry is where that framing becomes structural: research does not begin with code, it begins with a *registered hypothesis*.

### 6.1 Purpose
Record every research idea *as a hypothesis* — a falsifiable statement about market behavior — before it is tested, and track its status and lineage through the research lifecycle (doc 08).

### 6.2 What a hypothesis record holds
- **The statement:** the economic/behavioral claim being tested (e.g., "cross-sectional 6-month momentum in Nifty 500 earns a premium net of realistic costs").
- **Provenance of the idea:** where it came from (researcher intuition, literature, AI proposal per doc 10, or an observation from a prior experiment).
- **Status:** its position in the lifecycle — proposed, under validation, validated, invalidated, deployed, retired/decayed (owned operationally by the Research Engine, doc 08; recorded here).
- **Lineage:** links to the experiments that tested it, the results, and any hypotheses it derived from or spawned. This is what makes knowledge a *connected graph* rather than a pile of runs.

### 6.3 Why register before testing
Registering the hypothesis first is a honesty mechanism, not bureaucracy. It:

- **Defeats hindsight rationalization** — the claim is stated before the result is seen, so a strategy cannot be silently re-narrated to fit whatever the backtest happened to show.
- **Enables multiple-testing accounting** — because every hypothesis and every test is registered, the platform (via the Research Engine, doc 08) can account for how many things were tried, defeating the "report the best of 500 silent variants" trap.
- **Makes failures legible** — an invalidated hypothesis is a recorded, reusable piece of knowledge, not a deleted notebook.

### 6.4 Invariant
**No strategy is validated or promoted without a registered hypothesis.** The Research Engine's gates (doc 08) consult the registry; a strategy with no hypothesis lineage cannot advance. This binds the "strategy as hypothesis" philosophy to an enforceable structural rule.

---

## 7. The Knowledge Base

### 7.1 Purpose
Turn the raw ledger into *cumulative understanding*: a queryable, connected layer of hypotheses, results, observations, failures, and deployed strategies that answers "what do we know about this market?" and "have we tried this before?"

### 7.2 What it curates
- **Results in context** — not just a run's substrate, but what it *meant* (validated/invalidated, robust/fragile), linked to its hypothesis and its ledger record.
- **Observations** — durable notes and findings a researcher or AI records while investigating (e.g., "this factor decays sharply in high-volatility regimes"), attached to the relevant hypotheses/experiments.
- **Failures** — invalidated hypotheses and dead ends, retained deliberately so the same ground is never re-explored unknowingly. Failures are among the most valuable entries because they are the most often lost.
- **Deployed strategies** — the record of what reached paper/live, which validated artifact authorized it (doc 08 promotion), and how it has behaved since (fed by live experiments and Monitoring, doc 01).
- **Relationships** — the links among all of the above, so knowledge forms a navigable graph (this hypothesis derived from that observation; this failure motivated that variant).

### 7.3 Ledger vs. knowledge base (the critical distinction)
- The **ledger is immutable fact** — it never changes and is never wrong about what happened.
- The **knowledge base is curated meaning built on the ledger** — it can be annotated, re-interpreted, and enriched over time, but it must **never contradict the ledger** and is **never the source of truth**. Every knowledge-base claim traces back to ledger records that substantiate it.

This separation lets understanding evolve (you may reinterpret *why* something failed) without ever corrupting the record of *what* happened.

### 7.4 What it must never do
- Contradict or override the ledger.
- Become the source of truth (it is derived and curated on top of the ledger).
- Silently drop failures or negative results.

---

## 8. How Knowledge Compounds (the Core Value Loop)

This section makes the constitution's "research compounds" claim concrete as a loop:

```
   Hypothesis registered (6)  ──▶  Experiment run (03/01)  ──▶  Run Record in ledger (4)
        ▲                                                              │
        │                                                              ▼
   New/derived hypothesis  ◀──  Observation & interpretation  ◀──  Analytics metrics (01)
        │                          curated into Knowledge Base (7)    │
        └──────────────────────────────────────────────────────────  ┘
                     every pass leaves permanent, queryable residue
```

Each iteration of the research lifecycle deposits durable residue: a new hypothesis, a new immutable result, a new observation, a new confirmed failure. Because nothing is lost and everything is linked and queryable:

- The researcher never re-runs a dead idea unknowingly ("have we tried this?" is answerable).
- Every new idea can be checked against the full history of related results.
- The body of knowledge about Indian-market behavior grows monotonically, encoded durably rather than in fallible memory.
- AI assistants (doc 10) reason over this accumulated context, so their contributions compound alongside the researcher's.

The value of Algroww at year three is precisely this accumulated, connected, reproducible knowledge — which no fresh start could replicate. That is why this layer, not the backtester or the executor, is the true product.

---

## 9. Querying and Comparison

The knowledge layer is only valuable if it is *interrogable*. The Experiment Manager exposes query and comparison capabilities (contract-level; concrete query mechanics deferred to build):

- **"Have we tried this?"** — search hypotheses/experiments by idea, universe, features, parameters, or period.
- **Cross-experiment comparison** — retrieve the substrate of multiple runs so Analytics (doc 01) can compare them on common metrics (the Experiment Manager provides comparable records; Analytics computes the comparison — the metric definitions are not frozen into the ledger).
- **Lineage traversal** — follow the graph: which hypotheses spawned which, which experiments tested a hypothesis, which observations motivated a variant.
- **Status & portfolio-of-research views** — what is proposed, under validation, validated, deployed, or decayed (in concert with the Research Engine, doc 08).

Division of labor to prevent drift: the Experiment Manager owns *storage, provenance, and retrieval*; **Analytics owns metric computation and reporting** (doc 11); the **Research Engine owns lifecycle status and experimental-design decisions** (doc 08). This layer supplies comparable, reproducible records to both without absorbing their responsibilities.

---

## 10. Error Handling and Integrity Posture

Consistent with the platform-wide "fail loudly in research" rule, and heightened because this layer is the source of truth:

- **Incomplete records are rejected loudly.** A run that cannot supply full reproducible provenance does not get a partial ledger entry — the gap is surfaced and fixed, because a non-reproducible record silently poisons trust.
- **Immutability is enforced, not requested.** Attempts to alter a published record are prevented by design; corrections are new, linking records.
- **The ledger is authoritative on conflict.** If the knowledge base and the ledger ever disagree, the ledger wins and the knowledge base is corrected — never the reverse.
- **Integrity is auditable.** Because records are immutable and provenance is complete, any later-discovered issue can be traced to exactly which runs it affects and scoped precisely.
- **Negative results are protected.** The system actively prevents the silent loss of failures — deleting or hiding a failed hypothesis is not a supported operation.

---

## 11. Testing Strategy for the Experiment & Knowledge Layer

- **Record-completeness tests.** Assert that a run cannot be ledgered unless every reproducibility input (data snapshot, code versions, config, seeds) is present; partial records are rejected.
- **Immutability tests.** Assert published records cannot be edited or deleted; corrections append linking records.
- **Reproducibility round-trip tests.** Regenerating a run from its record yields an identical result (in concert with doc 03 §12) — the ultimate integrity check.
- **Provenance-reference tests.** Assert inputs are referenced by versioned handles, never mutable "latest" pointers; a snapshot reference reconstructs the exact data view (doc 02).
- **Hypothesis-gating tests.** Assert no strategy can be recorded as validated/promoted without a registered hypothesis lineage.
- **Ledger-vs-knowledge-base consistency tests.** Assert the knowledge base never contradicts the ledger and every knowledge claim traces to ledger records.
- **Failure-preservation tests.** Assert invalidated hypotheses/negative results are retained and queryable; there is no silent-drop path.

These encode the layer's defining invariants — immutability, completeness, reproducibility, hypothesis-gating, ledger-primacy, and failure-preservation — as failing builds.

---

## 12. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **Two-part design:** an immutable, append-only **Experiment Ledger** (raw fact) and a curated, queryable **Knowledge Base** (meaning) built on top of it; the ledger is the source of truth.
- **Every run — including live episodes — produces a complete, self-describing Run Record** with full versioned provenance; incomplete records are rejected.
- **Reproducibility is defined as regenerate-from-record → identical result**, relying on doc 02's bitemporal data store for the data side.
- **Research begins with a registered hypothesis**; no strategy is validated/promoted without one.
- **Failures and negative results are first-class, permanently retained.**
- **Clear division of labor:** this layer stores/retrieves; Analytics computes metrics; the Research Engine owns lifecycle decisions.

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **Physical storage technology** for the ledger and knowledge base (behind the Database Layer's storage contracts) — chosen against the query/lineage access patterns.
2. **Knowledge-base representation** — how relationships/lineage are modeled (e.g., graph vs. relational vs. document) for effective "have we tried this?" and lineage traversal.
3. **Query interface ergonomics** — how the researcher and AI assistants interrogate the knowledge base in practice.
4. **Observation-capture workflow** — how free-form observations are attached to hypotheses/experiments with minimal researcher friction.
5. **Retention/versioning granularity** for very large sweeps — how many near-identical records to retain vs. summarize, without violating reproducibility.

---

## 13. How This Unblocks the Rest of the Platform

With the experiment and knowledge layer specified:

- **The reproducibility promise made throughout docs 02–06 is now concretely owned** — the Run Record and its completeness invariant are defined here.
- **The Research Engine (doc 08)** can build lifecycle orchestration and multiple-testing accounting on top of the hypothesis registry and ledger, which this document establishes.
- **Analytics (doc 01)** has comparable, reproducible record substrate to compute and compare metrics over, without owning storage.
- **AI assistants (doc 10)** have a durable, queryable memory to reason over, so their contributions compound with the researcher's.
- **Live trading (doc 06)** deposits its episodes into the same ledger, so production behavior is analyzed and compared exactly like research — closing the loop back into the knowledge base.

The recommended next design document is **`08_RESEARCH_LIFECYCLE_ARCHITECTURE.md`**, which specifies the Research Engine that orchestrates hypotheses through validation, walk-forward, multiple-testing accounting, and the gated promotion path — the workflow that ties this knowledge layer to the pipeline below it.

---

*End of `docs/07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md`. This document governs the experiment ledger and knowledge base and must remain consistent with `docs/00`–`06`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their schemas, storage technologies, and query mechanics from this design.*
