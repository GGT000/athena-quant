# ADR-0007: Phase 5 surveillance and automation (live-vs-expected producer, decay loop)

- **Status:** Accepted
- **Date:** 2026-07-20
- **Deciders:** Project owner
- **Related:** `01_SYSTEM_ARCHITECTURE.md` §4.19 (Live-vs-Expected Surveillance); `08_RESEARCH_LIFECYCLE_ARCHITECTURE.md` §8 (decay detection and demotion), §4.3 (reversible transitions); `07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md` §4.3 (Run Record, live recorded like research), §7 (knowledge base); `11_ANALYTICS_ARCHITECTURE.md` §4–§5 (metrics and version-aware comparison); `05_PORTFOLIO_AND_RISK_ARCHITECTURE.md` §5.5 (kill-switch); ADR-0005 (fail-safe posture)

## Context

Phase 2 already delivered the decay **judgment and actor**: `DecayDetector` (a pure
classifier of a `DivergenceObservation` into a `DecaySignal`, erring cautious under
ambiguity) and `DecaySurveillance` (the actor that, on confirmed decay, drives a gated,
recorded, reversible demotion through the `ResearchEngine`, coordinates the Risk kill-switch
on severe decay, and deposits a durable knowledge observation). Analytics already computes
version-tagged metrics over any `RunSubstrate`; `RunOutputs` (the ledger substrate) is already
`RunSubstrate`-shaped; the `LiveRuntime` accumulates a live `equity_points()`/`fills()`
substrate; and the `KnowledgeBase.DeployedStrategyRecord` records which `authorizing_run_id`
validated a deployment.

What is missing is the **producer** the roadmap Phase 5 and doc 01 §4.19 name: the
Live-vs-Expected Surveillance subsystem that *continuously compares a deployed strategy's live
behaviour against the validated expectations recorded for it, and surfaces persistent,
meaningful divergence as the decay signal the Research Engine consumes*. Nothing yet turns a
live run plus its validated expectation into the `DivergenceObservation` the detector eats,
nothing runs that comparison in an automated batch over the deployed book, and nothing records
a live episode as a ledgered `RunRecord` so it can be surveilled the way research is.

Three facts shape how this is built:

- **The comparison must be version-aware (doc 11 §5).** Comparing a live metric against its
  validated expectation is only honest if the *same metric version* produced both numbers.
  Analytics already refuses to compare values of differing `MetricId`.
- **Surveillance signals; the Research Engine decides (doc 01 §4.19).** The producer must not
  demote, place orders, or mutate the ledger. It computes and surfaces; `DecaySurveillance`
  (already built) drives the reversible demotion through the engine.
- **Insufficient or unavailable evidence is an explicit state, never fabricated as healthy
  (constitution honesty rule; doc 11 §7).** A metric that Analytics reports unavailable on
  either side cannot be turned into a clean bill of health.

## Decision

We resolve the following for Phase 5. None alters a contract or a prior-phase invariant; they
are the concrete realisation of the deferred producer and its automation.

- **A version-aware divergence builder is the heart of the producer.** Given a `MetricId`, a
  live `RunSubstrate`, and the validated-expectation `RunSubstrate` (the authorizing run's
  outputs from the ledger), it computes the metric over *both* through one `AnalyticsEngine`
  and builds a `DivergenceObservation`. Version parity is structural — it is the *same*
  `MetricId` on both sides, so a mismatch is impossible by construction rather than by check.
  When Analytics reports the metric unavailable on either side, it returns an explicit
  `UnassessableExpectation` (a surfaced reason), never a `DivergenceObservation` — the
  honesty rule made a type. The persistence dimension (`samples`) is the count of live
  marked-to-market observations (the live equity curve length): the number of live data points
  actually supporting the measurement, not an injected guess.

- **Surveillance targets higher-is-better metrics in v1; lower-is-better orientation is a
  designed-for extension.** The `DivergenceObservation` contract is explicitly higher-is-better
  (shortfall = `(expected - observed) / expected`, e.g. an out-of-sample Sharpe or total
  return). The builder therefore surveils higher-is-better metrics (Sharpe, total/realized
  return) and documents that lower-is-better metrics (drawdown magnitude, volatility, cost
  drag) need a higher-is-better transform before they can be surveilled by the same detector.
  Inventing a decay orientation for risk metrics now would be un-specified semantics; the
  contract is honoured as written and the extension point is named.

- **`LiveVsExpectedSurveillance` is the doc 01 §4.19 subsystem and reads the knowledge base
  for expectations.** Given a deployed `StrategyId` and a live substrate, it resolves the
  strategy's `DeployedStrategyRecord` (hypothesis id + authorizing run id) from the
  `KnowledgeBase`, fetches the authorizing run's `RunOutputs` from the ledger as the
  validated-expectation substrate, builds the divergence, and — when assessable — feeds
  `DecaySurveillance.review`, returning a `SurveillanceOutcome` bundling the observation (or
  the unassessable reason) and the resulting `DecayReview` (or none). It never mutates the
  ledger (it reads through it) and never demotes (the engine does). It lives in the Research &
  Knowledge ring precisely because it must read the knowledge base — distinct from the
  foundation's system-health monitoring (doc 09 §7), which never reads validated expectations.

- **`SurveillanceCycle` is the automated mechanical loop.** It iterates
  `KnowledgeBase.deployments()` in deterministic `StrategyId` order and, for each, obtains the
  strategy's live substrate through an injected resolver (`StrategyId -> RunSubstrate | None`).
  A `None` result — no live data yet — is an honest skip, not a fabricated pass. It collects
  the per-strategy `SurveillanceOutcome`s. This is the "continuous, automated" pass over the
  deployed book; the *cadence* that invokes it stays a wiring concern above it, exactly as the
  `SessionRunner` owns cadence above `tick()` (doc 01 §4.13 discipline reused).

- **`LiveRunRecorder` records a live episode as a ledgered `RunRecord`, consuming the version
  accessors.** It turns a completed `LiveRuntime` (its `equity_points()`/`fills()` substrate)
  plus the wired components into a `RunRecord` appended to the ledger via `ExperimentManager`.
  It assembles `CodeProvenance` by *consuming* the version accessors the engines already
  expose — `allocation_version` (portfolio), `cost_model_version` and `slippage_version`
  (broker) — closing the tracked Phase-1/3 debt where those properties existed but no factory
  read them, and merging caller-supplied engine/strategy/feature/risk versions. The caller
  supplies the `DataProvenance` describing the **live** data window and its `as_of` knowledge
  bound, and the `RunConfiguration`/`EnvironmentFingerprint`, so nothing about the live data is
  fabricated: a live episode is recorded exactly like research (doc 07 §4.3), and the recorder
  refuses to invent a data snapshot it was not given. The record it produces is the real
  substrate the surveillance loop reads.

## Alternatives considered

- **Fold the producer into `DecaySurveillance`.** Rejected: it would merge the doc 01 §4.19
  *comparison/production* responsibility with the doc 08 §8 *judgment/action* responsibility,
  which the architecture separates deliberately (Monitoring signals; the Research Engine
  decides). Keeping the producer a distinct layer that emits a `DivergenceObservation` (or an
  unassessable reason) preserves that separation and keeps the detector a pure function.
- **Have the builder pick or default a metric.** Rejected: the metric under surveillance is a
  research decision that must be explicit and version-named, not a hidden default that could
  silently change what "decay" means. The `MetricId` is always supplied.
- **Support lower-is-better metrics now via a sign flip.** Rejected: the `DivergenceObservation`
  ratio and the detector's thresholds are defined for a higher-is-better quantity with a
  positive expected baseline; flipping the sign produces a negative expected baseline the
  detector already (correctly) treats as indeterminate. A faithful lower-is-better transform is
  a real design task, named as an extension rather than approximated.
- **Let the cycle discover live substrates itself from the ledger.** Rejected for v1: "the
  latest live run for a hypothesis" is a convention the ledger does not yet encode, and
  inventing one here would couple the cycle to an unspecified lookup. An injected resolver keeps
  the cycle honest (it surveils exactly what it is given) and testable, and the `LiveRunRecorder`
  gives a natural implementation of that resolver later without a new convention.
- **Fabricate a data snapshot for live recording.** Rejected: live data is not a fixed
  snapshot, and inventing a snapshot id would be the kind of dishonest provenance the ledger
  exists to prevent. The caller supplies a truthful live `DataProvenance` (window + `as_of`);
  the recorder assembles everything else it can read and refuses a partial record.

## Consequences

- **Easier:** the decay loop is now end-to-end and automatable — a live episode is recorded
  (with real, consumed provenance), Analytics computes version-tagged metrics over it, the
  producer compares it against the recorded validated expectation and emits an honest signal,
  and the existing gated/recorded/reversible demotion machinery acts. Running surveillance over
  the whole deployed book is one deterministic call. Everything is unit-tested with in-memory
  substrates and fakes; no network, no wall clock.
- **Harder / obligations:** only higher-is-better metrics are surveilled until the
  lower-is-better orientation extension is built; risk-metric decay is therefore not yet
  automated. The `SurveillanceCycle` depends on an injected live-substrate resolver, so wiring
  it to real recorded runs (via `LiveRunRecorder` output) is a composition step still to be
  done at the operational layer. The `LiveRunRecorder` requires a truthful live
  `DataProvenance` from the caller — it cannot manufacture one — which is the correct constraint
  but means the operator/bootstrap must supply the live data window and `as_of`.
