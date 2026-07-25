"""Live-vs-Expected Surveillance: the producer that feeds decay detection (doc 01 §4.19).

Phase 2 built the decay *judgment and actor* --- :class:`~algroww.research.surveillance.
DecayDetector` (a pure classifier) and :class:`~algroww.research.surveillance.DecaySurveillance`
(the actor that demotes, deposits knowledge, and coordinates the kill-switch). What neither
does is *produce* the :class:`~algroww.research.surveillance.DivergenceObservation` they consume:
nothing compared a deployed strategy's live realisation against the expectation its validation
recorded. That comparison is this module --- the doc 01 §4.19 subsystem --- split into two
layers so each stays honest and independently testable:

- :class:`DivergenceBuilder` is the *pure comparison*. Given a metric, a live run substrate, and
  the validated-expectation substrate (the authorising run's recorded outputs), it computes the
  **same** :class:`~algroww.research.analytics.MetricId` over both through one
  :class:`~algroww.research.analytics.AnalyticsEngine` --- so version parity is structural, not a
  check that could be forgotten (doc 11 §5) --- and assembles a ``DivergenceObservation``. When
  Analytics reports the metric unavailable on *either* side, it returns an explicit
  :class:`UnassessableExpectation` and never a fabricated observation: insufficient evidence is a
  surfaced state, never dressed up as a clean bill of health (the constitution's honesty rule,
  doc 11 §7). The persistence dimension ``samples`` is the count of live marked-to-market
  observations (the live equity-curve length) --- the real number of live data points behind the
  measurement, not an injected guess.

- :class:`LiveVsExpectedSurveillance` is the *coordinator*. It resolves which validated run
  authorised a deployment from the knowledge base, fetches that run's substrate from the ledger
  as the expectation, builds the divergence, and --- only when assessable --- hands it to the
  existing ``DecaySurveillance.review``. It signals; it never demotes, never trades, never
  mutates the ledger (doc 01 §4.19: Monitoring signals, the Research Engine decides).

**Metric orientation (v1 scope).** ``DivergenceObservation`` is defined for a *higher-is-better*
quantity: the detector's shortfall is ``(expected - observed) / expected`` against a positive
expected baseline (e.g. an out-of-sample Sharpe or total return). This module therefore surveils
higher-is-better metrics. A *lower-is-better* metric (drawdown magnitude, volatility, cost drag)
needs a higher-is-better transform before the same detector can judge it --- a real design task,
named here as a designed-for extension rather than approximated with an unspecified sign flip
(see ADR-0007).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId, StrategyId
from algroww.research.analytics import AnalyticsEngine, MetricId, MetricValue, RunSubstrate
from algroww.research.experiment import ExperimentLedger
from algroww.research.knowledge import KnowledgeBase
from algroww.research.surveillance import (
    DecayReview,
    DecaySurveillance,
    DivergenceObservation,
)

# --- The unassessable outcome (honesty made a type) --------------------------


@dataclass(frozen=True, slots=True)
class UnassessableExpectation:
    """Why a live-vs-expected comparison could not be formed (doc 11 §7).

    Returned instead of a :class:`DivergenceObservation` when the metric is unavailable on the
    live or the expected side --- too few equity points, a non-positive base, or missing
    substrate. It names the ``side`` (``"live"`` or ``"expected"``) and the underlying reason, so
    a caller surfaces the gap explicitly and never mistakes "could not measure" for "healthy".
    """

    hypothesis_id: HypothesisId
    metric_id: MetricId
    side: str
    reason: str

    def __post_init__(self) -> None:
        if self.side not in ("live", "expected"):
            raise ContractViolation("unassessable side must be 'live' or 'expected'")
        if not self.reason.strip():
            raise ContractViolation("an unassessable expectation must carry a reason")


#: The two possible results of building a divergence: an assessable observation, or an explicit
#: reason it could not be built. Callers must handle both --- there is no implicit healthy path.
DivergenceAssessment = DivergenceObservation | UnassessableExpectation


# --- The pure comparison ------------------------------------------------------


class DivergenceBuilder:
    """Builds a version-aware live-vs-expected divergence, or explains why it cannot (doc 01 §4.19).

    Holds one :class:`~algroww.research.analytics.AnalyticsEngine` and computes the *same*
    :class:`~algroww.research.analytics.MetricId` over both substrates, so the two operands are
    guaranteed to be the same metric definition at the same version (doc 11 §5) --- the honest
    basis for comparison. It reads substrate and mutates nothing.
    """

    def __init__(self, analytics: AnalyticsEngine) -> None:
        self._analytics = analytics

    def expected_metric_value(
        self, metric_id: MetricId, expected: RunSubstrate
    ) -> MetricValue:
        """Compute the expected-side metric over a validated substrate (pure, cacheable).

        Split out so a coordinator that surveils the *same* immutable authorising run repeatedly
        can compute this once and reuse it (doc 11 §5: an immutable substrate under a version-pinned
        metric yields one value), while the builder itself holds no cache and stays a pure function
        of its inputs. It carries the producing :class:`~algroww.research.analytics.MetricId` on the
        returned value, so :meth:`build` can verify version parity when the value is passed back in.
        """
        return self._analytics.compute(metric_id, expected)

    def build(
        self,
        *,
        hypothesis_id: HypothesisId,
        metric_id: MetricId,
        live: RunSubstrate,
        observed_at: datetime,
        expected: RunSubstrate | None = None,
        expected_value: MetricValue | None = None,
    ) -> DivergenceAssessment:
        """Compare ``live`` against the validated expectation under ``metric_id``.

        Provide the expectation exactly one of two ways: an ``expected`` substrate (the builder
        computes the metric over it) or a precomputed ``expected_value`` (from
        :meth:`expected_metric_value`, for a caller that caches it). Supplying both or neither is a
        misuse. A precomputed value must carry ``metric_id`` --- the structural parity guarantee is
        preserved even on the cached path, so the two operands can never be different metric
        versions (doc 11 §5).

        Returns a :class:`~algroww.research.surveillance.DivergenceObservation` when the metric is
        available on both sides, or an :class:`UnassessableExpectation` naming the side that could
        not be measured. The expected value is checked first so a missing validated baseline (the
        more fundamental gap) is the reason surfaced. ``samples`` is the number of live
        marked-to-market observations --- ``len(live.equity_curve())`` --- so the persistence the
        detector weighs is the real count of live data points, not an assumption.
        """
        if (expected is None) == (expected_value is None):
            raise ContractViolation(
                "build requires exactly one of 'expected' substrate or 'expected_value'"
            )
        if expected_value is None:
            assert expected is not None  # narrowed by the exactly-one guard above
            expected_value = self._analytics.compute(metric_id, expected)
        elif expected_value.metric_id != metric_id:
            raise ContractViolation(
                f"precomputed expected_value carries {expected_value.metric_id}, "
                f"not the requested {metric_id}"
            )
        if not expected_value.is_available:
            return UnassessableExpectation(
                hypothesis_id=hypothesis_id,
                metric_id=metric_id,
                side="expected",
                reason=(
                    f"validated expectation for {metric_id} is unavailable: "
                    f"{expected_value.unavailable_reason}"
                ),
            )
        live_value = self._analytics.compute(metric_id, live)
        if not live_value.is_available:
            return UnassessableExpectation(
                hypothesis_id=hypothesis_id,
                metric_id=metric_id,
                side="live",
                reason=(
                    f"live {metric_id} is unavailable: {live_value.unavailable_reason}"
                ),
            )
        return DivergenceObservation(
            hypothesis_id=hypothesis_id,
            metric=str(metric_id),
            expected=expected_value.require(),
            observed=live_value.require(),
            samples=len(live.equity_curve()),
            observed_at=observed_at,
        )


# --- The coordinator (doc 01 §4.19) ------------------------------------------


@dataclass(frozen=True, slots=True)
class SurveillanceOutcome:
    """The self-describing result of surveilling one deployed strategy (doc 01 §4.19).

    Carries the strategy and hypothesis surveilled, the ``assessment`` (a
    :class:`~algroww.research.surveillance.DivergenceObservation` when measurable, otherwise the
    :class:`UnassessableExpectation` explaining why), and the ``review`` the decay actor returned
    --- ``None`` exactly when the assessment was unassessable, so an all-clear is never conflated
    with an inability to measure.
    """

    strategy_id: StrategyId
    hypothesis_id: HypothesisId
    assessment: DivergenceAssessment
    review: DecayReview | None

    def __post_init__(self) -> None:
        # The "honesty made a type" discipline applied to the output: review presence and
        # assessability are two names for one fact, enforced at construction so a future refactor
        # cannot make ``review is None`` mean anything other than "could not measure". An
        # assessable observation always carries the actor's review; an unassessable one never does.
        assessable = isinstance(self.assessment, DivergenceObservation)
        if assessable and self.review is None:
            raise ContractViolation(
                "an assessable outcome must carry the decay review it produced"
            )
        if not assessable and self.review is not None:
            raise ContractViolation(
                "an unassessable outcome must not carry a review (nothing was measured to review)"
            )

    @property
    def is_assessable(self) -> bool:
        return isinstance(self.assessment, DivergenceObservation)


class LiveVsExpectedSurveillance:
    """The Live-vs-Expected Surveillance subsystem (doc 01 §4.19).

    Bridges three existing seams into the continuous monitoring loop the roadmap names: it reads
    the *knowledge base* to learn which validated run authorised a deployment, reads the *ledger*
    for that run's recorded substrate (the validated expectation), uses a :class:`DivergenceBuilder`
    to compare it against the live substrate, and --- only when the comparison is assessable ---
    hands the observation to the Phase-2 :class:`~algroww.research.surveillance.DecaySurveillance`
    actor.

    It lives in the Research & Knowledge ring precisely because it must read validated
    expectations from the knowledge base --- unlike the foundation's system-health monitoring
    (doc 09 §7), which watches operational liveness and never reads the knowledge base. It
    *signals*: it computes and surfaces divergence and lets the decay actor drive the gated,
    recorded, reversible demotion through the Research Engine. It never demotes, trades, or
    mutates the ledger itself (doc 01 §4.19).
    """

    def __init__(
        self,
        *,
        knowledge: KnowledgeBase,
        ledger: ExperimentLedger,
        builder: DivergenceBuilder,
        surveillance: DecaySurveillance,
    ) -> None:
        self._knowledge = knowledge
        self._ledger = ledger
        self._builder = builder
        self._surveillance = surveillance
        # The expected side is an immutable authorising run measured under a version-pinned metric,
        # so its value is constant across passes (doc 11 §5). This loop runs continuously and grows,
        # so the expected metric is computed once per (run, metric) and reused; the cache lives
        # here, in the coordinator, never in the pure builder.
        self._expected_cache: dict[tuple[RunId, MetricId], MetricValue] = {}

    def is_live(self, strategy_id: StrategyId) -> bool:
        """Whether a deployed strategy is currently at a live stage (doc 08 §8).

        The authority is the Research Engine's *current* stage, not the deployment record's static
        ``stage`` snapshot (which goes stale the moment a prior surveillance pass demotes the
        strategy). A strategy demoted out of the live band by an earlier pass is no longer under
        surveillance; the automated cycle consults this to skip it rather than crash the actor,
        which refuses to review a non-live hypothesis. A strategy with no deployment is not live.
        """
        deployment = self._knowledge.deployment_of(strategy_id)
        if deployment is None:
            return False
        return self._surveillance.is_under_surveillance(deployment.hypothesis_id)

    def review_deployed(
        self,
        *,
        strategy_id: StrategyId,
        metric_id: MetricId,
        live: RunSubstrate,
        observed_at: datetime,
    ) -> SurveillanceOutcome:
        """Surveil one deployed strategy against its recorded validated expectation.

        Resolves the strategy's deployment record (its hypothesis and authorising run), fetches
        the authorising run's substrate from the ledger as the expectation, and builds the
        divergence. When the comparison is assessable it is reviewed by the decay actor and the
        resulting :class:`~algroww.research.surveillance.DecayReview` is returned in the outcome;
        when it is not, the outcome carries the :class:`UnassessableExpectation` and a ``None``
        review. A strategy with no deployment record is a misuse (only deployed strategies are
        under surveillance) and is refused loudly.
        """
        deployment = self._knowledge.deployment_of(strategy_id)
        if deployment is None:
            raise ContractViolation(
                f"{strategy_id} has no deployment record; only deployed strategies are "
                "under live-vs-expected surveillance"
            )
        run_id = deployment.authorizing_run_id
        cache_key = (run_id, metric_id)
        expected_value = self._expected_cache.get(cache_key)
        if expected_value is None:
            expected = self._ledger.get(run_id).outputs
            expected_value = self._builder.expected_metric_value(metric_id, expected)
            self._expected_cache[cache_key] = expected_value
        assessment = self._builder.build(
            hypothesis_id=deployment.hypothesis_id,
            metric_id=metric_id,
            live=live,
            observed_at=observed_at,
            expected_value=expected_value,
        )
        review = (
            self._surveillance.review(assessment)
            if isinstance(assessment, DivergenceObservation)
            else None
        )
        return SurveillanceOutcome(
            strategy_id=strategy_id,
            hypothesis_id=deployment.hypothesis_id,
            assessment=assessment,
            review=review,
        )


# --- The automated pass over the deployed book (doc 01 §4.19) -----------------

#: How the cycle obtains a deployed strategy's live substrate. Returning ``None`` means "no live
#: data yet" --- an honest skip, distinct from a strategy whose live run merely lacks a metric.
LiveSubstrateResolver = Callable[[StrategyId], RunSubstrate | None]


class LedgerLiveSubstrateResolver:
    """A concrete :data:`LiveSubstrateResolver` backed by recorded live runs in the ledger.

    The operational-layer wiring the cycle needs: each live session, once recorded by
    :class:`~algroww.research.live_recording.LiveRunRecorder`, is a :class:`~algroww.research.
    experiment.RunRecord` in the ledger. This resolver holds the mapping from a deployed strategy
    to the :class:`~algroww.foundation.core.identifiers.RunId` of its *current* live run and returns
    that run's outputs as the live substrate. A strategy absent from the map --- one with no
    recorded live run yet --- resolves to ``None``, the cycle's honest "not yet surveilled" skip.

    The map is the operational registry the app maintains (updated whenever a fresh live run is
    recorded for a strategy); keeping it here rather than inside the cycle preserves the cycle's
    purity and lets the wiring be swapped without touching the surveillance logic.
    """

    def __init__(
        self, ledger: ExperimentLedger, live_runs: Mapping[StrategyId, RunId]
    ) -> None:
        self._ledger = ledger
        self._live_runs = dict(live_runs)

    def __call__(self, strategy_id: StrategyId) -> RunSubstrate | None:
        run_id = self._live_runs.get(strategy_id)
        if run_id is None:
            return None
        return self._ledger.get(run_id).outputs


class SkipReason(StrEnum):
    """Why a deployed strategy was not surveilled this pass --- named, never silent (doc 11 §7)."""

    #: The resolver returned no live substrate: no recorded live run for the strategy yet.
    NO_LIVE_DATA = "no_live_data"
    #: The deployment declares no ``surveilled_metric`` --- no honest metric to judge it by.
    NO_SURVEILLED_METRIC = "no_surveilled_metric"
    #: The strategy is no longer at a live stage (demoted/retired by an earlier pass); off the loop.
    NOT_LIVE_STAGE = "not_live_stage"


@dataclass(frozen=True, slots=True)
class SkippedStrategy:
    """A deployed strategy the cycle did not surveil, with the explicit reason it was skipped."""

    strategy_id: StrategyId
    reason: SkipReason


@dataclass(frozen=True, slots=True)
class SurveillanceCycleReport:
    """The result of one automated surveillance pass over the deployed book (doc 01 §4.19).

    ``outcomes`` are the per-strategy :class:`SurveillanceOutcome`\\ s in deterministic strategy-id
    order; ``skipped`` names the deployed strategies that were *not* surveilled and the
    :class:`SkipReason` for each. Skips are reported, not hidden: no live data, no declared metric,
    and no-longer-live are three distinct, surfaced states --- none of them is ever silently treated
    as a clean bill of health.
    """

    outcomes: Sequence[SurveillanceOutcome]
    skipped: Sequence[SkippedStrategy]


class SurveillanceCycle:
    """Runs Live-vs-Expected Surveillance over every deployed strategy (doc 01 §4.19).

    The automated, mechanical part of the research loop: it iterates
    :meth:`~algroww.research.knowledge.KnowledgeBase.deployments` in deterministic strategy-id
    order and, for each strategy still at a live stage that has both a declared surveillance metric
    and resolvable live data, runs the :class:`LiveVsExpectedSurveillance` producer. Each strategy
    is judged on *its own* validated metric (``DeployedStrategyRecord.surveilled_metric``), never a
    single book-wide metric one strategy may never have been validated on --- the same
    version-parity honesty the builder enforces, carried up to the batch pass. The *cadence* that
    invokes a cycle stays a wiring concern above this class --- exactly as the session runner owns
    cadence above a single live tick (doc 01 §4.13 discipline) --- so the cycle itself is a pure,
    deterministic, wall-clock-free pass.
    """

    def __init__(
        self,
        *,
        knowledge: KnowledgeBase,
        producer: LiveVsExpectedSurveillance,
        resolve_live: LiveSubstrateResolver,
    ) -> None:
        self._knowledge = knowledge
        self._producer = producer
        self._resolve_live = resolve_live

    def run(self, *, observed_at: datetime) -> SurveillanceCycleReport:
        """Surveil every currently-live deployed strategy as of ``observed_at``.

        Each strategy is surveilled under its own ``surveilled_metric``; there is no book-wide
        metric parameter, so a strategy is never judged on a metric it was not validated on. A
        deployment is skipped --- with a named :class:`SkipReason` --- when it is no longer at a
        live stage, declares no metric, or has no resolvable live data. Iteration is sorted by
        strategy id so the report --- and any demotions it triggers through the actor --- is
        reproducible regardless of deployment insertion order.
        """
        outcomes: list[SurveillanceOutcome] = []
        skipped: list[SkippedStrategy] = []
        deployments = sorted(
            self._knowledge.deployments(), key=lambda record: record.strategy_id.value
        )
        for deployment in deployments:
            strategy_id = deployment.strategy_id
            if not self._producer.is_live(strategy_id):
                skipped.append(SkippedStrategy(strategy_id, SkipReason.NOT_LIVE_STAGE))
                continue
            if deployment.surveilled_metric is None:
                skipped.append(
                    SkippedStrategy(strategy_id, SkipReason.NO_SURVEILLED_METRIC)
                )
                continue
            live = self._resolve_live(strategy_id)
            if live is None:
                skipped.append(SkippedStrategy(strategy_id, SkipReason.NO_LIVE_DATA))
                continue
            outcomes.append(
                self._producer.review_deployed(
                    strategy_id=strategy_id,
                    metric_id=deployment.surveilled_metric,
                    live=live,
                    observed_at=observed_at,
                )
            )
        return SurveillanceCycleReport(outcomes=tuple(outcomes), skipped=tuple(skipped))

