"""Live-vs-Expected Surveillance: the producer that feeds decay detection (doc 01 §4.19).

Phase 2 built the decay *judgment and actor* --- :class:`~athena.research.surveillance.
DecayDetector` (a pure classifier) and :class:`~athena.research.surveillance.DecaySurveillance`
(the actor that demotes, deposits knowledge, and coordinates the kill-switch). What neither
does is *produce* the :class:`~athena.research.surveillance.DivergenceObservation` they consume:
nothing compared a deployed strategy's live realisation against the expectation its validation
recorded. That comparison is this module --- the doc 01 §4.19 subsystem --- split into two
layers so each stays honest and independently testable:

- :class:`DivergenceBuilder` is the *pure comparison*. Given a metric, a live run substrate, and
  the validated-expectation substrate (the authorising run's recorded outputs), it computes the
  **same** :class:`~athena.research.analytics.MetricId` over both through one
  :class:`~athena.research.analytics.AnalyticsEngine` --- so version parity is structural, not a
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

from dataclasses import dataclass
from datetime import datetime

from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import HypothesisId
from athena.research.analytics import AnalyticsEngine, MetricId, RunSubstrate
from athena.research.surveillance import DivergenceObservation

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

    Holds one :class:`~athena.research.analytics.AnalyticsEngine` and computes the *same*
    :class:`~athena.research.analytics.MetricId` over both substrates, so the two operands are
    guaranteed to be the same metric definition at the same version (doc 11 §5) --- the honest
    basis for comparison. It reads substrate and mutates nothing.
    """

    def __init__(self, analytics: AnalyticsEngine) -> None:
        self._analytics = analytics

    def build(
        self,
        *,
        hypothesis_id: HypothesisId,
        metric_id: MetricId,
        live: RunSubstrate,
        expected: RunSubstrate,
        observed_at: datetime,
    ) -> DivergenceAssessment:
        """Compare ``live`` against the validated ``expected`` under ``metric_id``.

        Returns a :class:`~athena.research.surveillance.DivergenceObservation` when the metric is
        available on both sides, or an :class:`UnassessableExpectation` naming the side that could
        not be measured. The expected value is checked first so a missing validated baseline (the
        more fundamental gap) is the reason surfaced. ``samples`` is the number of live
        marked-to-market observations --- ``len(live.equity_curve())`` --- so the persistence the
        detector weighs is the real count of live data points, not an assumption.
        """
        expected_value = self._analytics.compute(metric_id, expected)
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
