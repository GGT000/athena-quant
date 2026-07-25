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
  automated. The `LiveRunRecorder` requires a truthful live
  `DataProvenance` from the caller — it cannot manufacture one — which is the correct constraint
  but means the operator/bootstrap must supply the live data window and `as_of`.

## Addendum: Phase 5 review resolutions

The Phase 5 review raised six items beyond the deferred-by-design work above; five were
implemented and one closed as a false positive. This addendum records the decisions so the
main body's forward-looking language (which described some of these as later composition steps)
is not read as still-open.

- **Per-strategy surveilled metric (was: "single metric across the book").** The original
  `SurveillanceCycle.run(metric_id, observed_at)` surveilled the whole deployed book under one
  book-wide metric — a strategy validated on Sharpe could be judged on total return, exactly the
  version-mismatch dishonesty the builder's structural parity was built to prevent.
  `DeployedStrategyRecord` now carries the optional `surveilled_metric: MetricId` a strategy was
  validated on, and `run` reads it per strategy (the `metric_id` parameter is dropped). A
  deployment with no declared metric is skipped with `SkipReason.NO_SURVEILLED_METRIC` rather
  than judged on a guessed one. This closes the "designed-for extension" note.
- **Concrete live-substrate resolver (was: "a composition step still to be done").**
  `LedgerLiveSubstrateResolver` ships: constructed with the ledger plus a
  `Mapping[StrategyId, RunId]` of the most-recent live-tagged run per strategy, its `__call__`
  returns that run's outputs (or `None`, an honest skip). This is the operational-layer wiring
  the main body deferred; the integration test now drives the cycle through it instead of an
  inline function.
- **Expected-value caching.** `LiveVsExpectedSurveillance` computes the expected metric once per
  `(run_id, metric_id)` and reuses it: the authorising run's outputs are immutable and the
  metric is version-pinned, so recomputing every pass was pure waste in a loop designed to run
  continuously. The cache lives in the coordinator; the `DivergenceBuilder` stays a pure
  function (it now also accepts a precomputed `expected_value`, guarded so exactly one of the
  substrate or the value is supplied and its `metric_id` matches).
- **Liveness filter + structured skips.** The cycle now surveils only strategies still at a live
  stage (via the engine's `stage_of`, not the deployment's stale stage snapshot); a
  demoted/retired strategy is skipped with `SkipReason.NOT_LIVE_STAGE`. This also fixes a latent
  crash: `DecaySurveillance.review` raises on a non-live hypothesis, so a retired deployment left
  in the book would have aborted the whole pass. `SurveillanceCycleReport.skipped` now carries
  `SkippedStrategy(strategy_id, reason)` records instead of bare ids.
- **Outcome invariant made structural.** `SurveillanceOutcome` enforces in `__post_init__` that
  `review is None` **iff** the assessment is not a `DivergenceObservation` — the "no review
  because unassessable" vs "no review because healthy" distinction can no longer silently break
  under a future refactor. The `LiveRunRecorder` derived-keys guard is likewise now built from
  the version-accessor maps (single source of truth) rather than a hardcoded triple.
- **Auth-header "bug" — closed as a false positive (second time).** The review re-flagged
  `upstox_transport.py` and `upstox_data.py` as sending a literal `"******"` Authorization
  header. Reading the raw bytes (measuring length and substring presence to defeat the
  secret-masking display layer that renders `Bearer {token}` as `******`) confirms both files
  send `f"Bearer {self._access_token}"` and no pinning test asserts the literal `"******"`. A
  durable data-side pinning test (`test_request_carries_the_bearer_access_token_not_a_masked_literal`)
  now asserts the header equals `"Bearer <token>"` so the artifact cannot be re-raised as a bug.

Still deferred by design (unchanged): the lower-is-better metric orientation transform.
