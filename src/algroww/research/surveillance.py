"""Decay detection and demotion surveillance (doc 08 §8).

The research lifecycle does not end at production. An edge that was genuinely real can stop
working --- regimes change, inefficiencies get arbitraged away, structure shifts --- so
**continuous monitoring is a permanent stage** and demotion is a first-class, *expected*
transition. This module is the seam between the Monitoring subsystem (doc 01), which
continuously compares live behaviour against a strategy's validated expectations, and the
Research Engine (doc 08 §4), which drives a decayed strategy back down the ladder.

Two components, cleanly separated:

- :class:`DecayDetector` is a *pure* judgment. Given a divergence observation --- a live metric
  against the value validation predicted, plus how many samples support it --- it returns a
  :class:`DecaySignal` classifying the decay. It never acts. Crucially it **errs cautious**
  under ambiguity: too few samples to establish persistence, or a non-positive expectation it
  cannot form a ratio against, yields :attr:`DecaySeverity.INDETERMINATE` --- explicitly *not*
  a clean bill of health. Insufficient data is an explicit state, never fabricated as "fine"
  (the constitution's honesty rule), and it never rashly demotes on what might be noise.
- :class:`DecaySurveillance` is the *actor*. It consults the detector and, on confirmed decay,
  drives demotion through the Research Engine's existing gated, recorded, reversible machinery
  (doc 08 §4.3) --- reducing exposure one rung for degradation, returning a strategy to
  research for severe decay --- and coordinates a *severe* case with the Risk Engine's
  kill-switch (doc 05 §5.5). An indeterminate signal is surfaced for human review, never
  auto-demoted; a healthy signal does nothing.

Demotion is knowledge: because it flows through the Research Engine, every move is recorded
(doc 08 §4.3), and the surveillance layer additionally deposits a durable observation of *why*
a strategy decayed (doc 07) when a knowledge base is wired --- a retirement or demotion is
never a silent deletion.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from algroww.domain.risk import KillSwitch
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId
from algroww.research.knowledge import AuthorKind, KnowledgeBase, ResearchObservation
from algroww.research.lifecycle import (
    LifecycleStage,
    ResearchEngine,
    StageTransition,
    is_live_stage,
    ladder_rank,
    stage_at_rank,
)

# --- Severity classification --------------------------------------------------


class DecaySeverity(StrEnum):
    """How a live strategy's performance compares to its validated expectation (doc 08 §8).

    :attr:`NONE` is a *confirmed* clean bill of health --- enough samples, within tolerance.
    :attr:`INDETERMINATE` is the cautious verdict when decay can be neither confirmed nor ruled
    out (too few samples, or a baseline no ratio can be formed against); it is deliberately not
    :attr:`NONE`. :attr:`DEGRADED` and :attr:`SEVERE` are confirmed, persistent shortfalls of
    increasing magnitude.
    """

    NONE = "none"
    INDETERMINATE = "indeterminate"
    DEGRADED = "degraded"
    SEVERE = "severe"


@dataclass(frozen=True, slots=True)
class DivergenceObservation:
    """A live metric measured against the value validation predicted (doc 08 §8).

    ``expected`` is the validated expectation (higher-is-better, e.g. an out-of-sample Sharpe),
    ``observed`` is the live realisation, and ``samples`` is how many live observations support
    it --- the persistence dimension, because a single bad day is not decay. ``observed_at``
    timestamps the measurement so any deposited knowledge is deterministic and ordered.
    """

    hypothesis_id: HypothesisId
    metric: str
    expected: Decimal
    observed: Decimal
    samples: int
    observed_at: datetime

    def __post_init__(self) -> None:
        if not self.metric.strip():
            raise ContractViolation("a divergence observation must name a metric")
        if self.samples < 0:
            raise ContractViolation("sample count cannot be negative")
        if self.observed_at.tzinfo is None or self.observed_at.tzinfo.utcoffset(
            self.observed_at
        ) is None:
            raise ContractViolation("observation timestamp must be timezone-aware")


@dataclass(frozen=True, slots=True)
class DecaySignal:
    """The detector's classification of one divergence observation (doc 08 §8).

    ``shortfall`` is the relative departure below expectation (``(expected - observed) /
    expected``); it is ``None`` when the detector could not compute one (an indeterminate
    baseline). The ``reason`` is human-readable and becomes part of the recorded demotion.
    """

    hypothesis_id: HypothesisId
    severity: DecaySeverity
    shortfall: Decimal | None
    reason: str


@dataclass(frozen=True, slots=True)
class DecayPolicy:
    """The thresholds that separate healthy, degraded, and severe decay (doc 08 §8).

    ``mild_shortfall`` is the tolerance band: a relative shortfall at or below it is noise, not
    decay. Between it and ``severe_shortfall`` is degradation; beyond ``severe_shortfall`` is
    severe. ``min_samples`` is the persistence requirement --- below it the detector refuses to
    conclude anything and returns :attr:`DecaySeverity.INDETERMINATE`.
    """

    mild_shortfall: Decimal = Decimal("0.25")
    severe_shortfall: Decimal = Decimal("0.50")
    min_samples: int = 20

    def __post_init__(self) -> None:
        if self.mild_shortfall <= 0:
            raise ContractViolation("mild shortfall threshold must be positive")
        if self.severe_shortfall <= self.mild_shortfall:
            raise ContractViolation("severe threshold must exceed the mild threshold")
        if self.min_samples < 1:
            raise ContractViolation("min_samples must be at least 1")


class DecayDetector:
    """A pure classifier of live-vs-expected divergence (doc 08 §8). It never acts."""

    def __init__(self, policy: DecayPolicy | None = None) -> None:
        self._policy = policy if policy is not None else DecayPolicy()

    def assess(self, observation: DivergenceObservation) -> DecaySignal:
        """Classify one observation, erring cautious when decay cannot be confirmed or ruled out."""
        if observation.expected <= 0:
            return DecaySignal(
                hypothesis_id=observation.hypothesis_id,
                severity=DecaySeverity.INDETERMINATE,
                shortfall=None,
                reason=(
                    "expected baseline is non-positive; live health cannot be confirmed "
                    "(cautious: not certified healthy)"
                ),
            )
        if observation.samples < self._policy.min_samples:
            return DecaySignal(
                hypothesis_id=observation.hypothesis_id,
                severity=DecaySeverity.INDETERMINATE,
                shortfall=None,
                reason=(
                    f"only {observation.samples} of {self._policy.min_samples} samples; "
                    "persistence cannot be established (cautious: not certified healthy)"
                ),
            )
        shortfall = (observation.expected - observation.observed) / observation.expected
        if shortfall <= self._policy.mild_shortfall:
            return DecaySignal(
                hypothesis_id=observation.hypothesis_id,
                severity=DecaySeverity.NONE,
                shortfall=shortfall,
                reason=(
                    f"live {observation.metric} within tolerance of expectation "
                    f"(shortfall {shortfall})"
                ),
            )
        if shortfall <= self._policy.severe_shortfall:
            return DecaySignal(
                hypothesis_id=observation.hypothesis_id,
                severity=DecaySeverity.DEGRADED,
                shortfall=shortfall,
                reason=(
                    f"live {observation.metric} degraded: shortfall {shortfall} exceeds "
                    f"tolerance {self._policy.mild_shortfall}"
                ),
            )
        return DecaySignal(
            hypothesis_id=observation.hypothesis_id,
            severity=DecaySeverity.SEVERE,
            shortfall=shortfall,
            reason=(
                f"live {observation.metric} severely decayed: shortfall {shortfall} exceeds "
                f"severe threshold {self._policy.severe_shortfall}"
            ),
        )


# --- The surveillance actor ---------------------------------------------------


class SurveillanceAction(StrEnum):
    """What the surveillance layer did in response to a decay signal."""

    NONE = "none"
    FLAGGED_FOR_REVIEW = "flagged_for_review"
    DEMOTED = "demoted"
    HALTED = "halted"


@dataclass(frozen=True, slots=True)
class DecayReview:
    """The recorded outcome of one surveillance pass (doc 08 §8).

    Fully self-describing: the classifying signal, the action taken, the demotion transition (if
    any --- reversible and itself recorded by the engine), and whether the Risk kill-switch was
    tripped.
    """

    hypothesis_id: HypothesisId
    signal: DecaySignal
    action: SurveillanceAction
    transition: StageTransition | None
    kill_switch_tripped: bool


class DecaySurveillance:
    """Turns decay signals into gated, recorded, reversible demotions (doc 08 §8).

    Wires a :class:`DecayDetector` to the :class:`~algroww.research.lifecycle.ResearchEngine` and,
    optionally, the Risk :class:`~algroww.domain.risk.KillSwitch` (severe decay coordinates with
    it, doc 05 §5.5) and a knowledge base (into which a decay observation is deposited, doc 07).

    Only *live* strategies (paper trading and beyond) are under surveillance --- reviewing a
    strategy still in research is a misuse and is refused. ``severe_research_stage`` is where a
    severe decay returns a strategy ("back to research"); a degradation instead steps exposure
    down exactly one rung.
    """

    def __init__(
        self,
        *,
        detector: DecayDetector,
        engine: ResearchEngine,
        kill_switch: KillSwitch | None = None,
        knowledge: KnowledgeBase | None = None,
        severe_research_stage: LifecycleStage = LifecycleStage.WALK_FORWARD_VALIDATION,
    ) -> None:
        if is_live_stage(severe_research_stage) or (
            ladder_rank(severe_research_stage)
            < ladder_rank(LifecycleStage.HISTORICAL_VALIDATION)
        ):
            raise ContractViolation(
                "severe_research_stage must be a non-live validation stage to return to"
            )
        self._detector = detector
        self._engine = engine
        self._kill_switch = kill_switch
        self._knowledge = knowledge
        self._severe_stage = severe_research_stage
        self._deposit_seq = 0

    def is_under_surveillance(self, hypothesis_id: HypothesisId) -> bool:
        """Whether a hypothesis is currently at a live stage and thus subject to :meth:`review`.

        The read-only predicate behind the live-vs-expected cycle's skip decision: it lets a
        caller ask "would reviewing this crash?" without catching the :class:`ContractViolation`
        that :meth:`review` raises for a non-live hypothesis. The authority is the engine's current
        stage, so a strategy demoted out of the live band by an earlier pass reads as no longer
        under surveillance.
        """
        return is_live_stage(self._engine.stage_of(hypothesis_id))

    def review(self, observation: DivergenceObservation) -> DecayReview:
        """Assess one observation and act on confirmed decay (doc 08 §8)."""
        current = self._engine.stage_of(observation.hypothesis_id)  # also gates on registration
        if not is_live_stage(current):
            raise ContractViolation(
                f"{observation.hypothesis_id} is at {current}, not a live stage; only "
                "paper/deployed strategies are under surveillance"
            )
        signal = self._detector.assess(observation)

        if signal.severity is DecaySeverity.NONE:
            return DecayReview(
                hypothesis_id=observation.hypothesis_id,
                signal=signal,
                action=SurveillanceAction.NONE,
                transition=None,
                kill_switch_tripped=False,
            )
        if signal.severity is DecaySeverity.INDETERMINATE:
            # Cautious: surfaced for a human, never auto-demoted on unconfirmed data, and
            # explicitly not certified healthy.
            return DecayReview(
                hypothesis_id=observation.hypothesis_id,
                signal=signal,
                action=SurveillanceAction.FLAGGED_FOR_REVIEW,
                transition=None,
                kill_switch_tripped=False,
            )

        target = self._demotion_target(current, signal.severity)
        transition = self._engine.demote(
            observation.hypothesis_id, to_stage=target, reason=signal.reason
        )

        tripped = False
        if signal.severity is DecaySeverity.SEVERE and self._kill_switch is not None:
            self._kill_switch.trip(
                f"severe decay in {observation.hypothesis_id}: {signal.reason}"
            )
            tripped = True

        self._deposit_knowledge(observation, signal)

        action = (
            SurveillanceAction.HALTED
            if signal.severity is DecaySeverity.SEVERE
            else SurveillanceAction.DEMOTED
        )
        return DecayReview(
            hypothesis_id=observation.hypothesis_id,
            signal=signal,
            action=action,
            transition=transition,
            kill_switch_tripped=tripped,
        )

    def _demotion_target(
        self, current: LifecycleStage, severity: DecaySeverity
    ) -> LifecycleStage:
        """Where to demote to: one rung down for degradation, back to research for severe."""
        current_rank = ladder_rank(current)
        if severity is DecaySeverity.SEVERE:
            target_rank = min(ladder_rank(self._severe_stage), current_rank - 1)
        else:
            target_rank = current_rank - 1
        return stage_at_rank(target_rank)

    def _deposit_knowledge(
        self, observation: DivergenceObservation, signal: DecaySignal
    ) -> None:
        if self._knowledge is None:
            return
        # A monotonic per-surveillance counter guarantees a unique observation id even when
        # two reviews share a (hypothesis, metric, observed_at) tuple --- e.g. a replay or a
        # batch pass measuring the same instant twice --- so record_observation's duplicate-id
        # guard can never reject an otherwise-legitimate deposit by accident. The sequence is
        # deterministic given the review order, preserving reproducibility.
        self._deposit_seq += 1
        observation_id = (
            f"decay:{observation.hypothesis_id}:{observation.metric}:"
            f"{observation.observed_at.isoformat()}:{self._deposit_seq}"
        )
        self._knowledge.record_observation(
            ResearchObservation(
                observation_id=observation_id,
                text=signal.reason,
                author_kind=AuthorKind.AI,
                author="monitoring",
                created_at=observation.observed_at,
                subjects=(observation.hypothesis_id,),
            )
        )
