"""The Research Engine: the lifecycle state machine (doc 08 §4, §7).

This module is the orchestrating authority of the research operating system. It drives each
hypothesis through the scientific lifecycle the constitution defines --- idea, hypothesis,
feature engineering, historical validation, walk-forward validation, paper trading, small
capital, production, continuous monitoring --- and it makes that progression *disciplined*
rather than aspirational by enforcing, in code, the invariants doc 08 §4.3 mandates:

- **No stage is skipped.** :meth:`ResearchEngine.promote` advances a hypothesis exactly one
  rung up the ladder; there is no API that jumps from historical validation to production.
  The increasing cost/realism ordering (doc 08 §4.2) is therefore structural.
- **Registration precedes everything.** Every method refuses a hypothesis the
  :class:`~algroww.research.experiment.HypothesisRegistry` has never seen (doc 07 §6.4).
- **Every transition is recorded.** Advancements, holds, demotions, invalidations, and
  retirements are all appended to an immutable transition log, *and* projected onto the coarse
  :class:`~algroww.research.experiment.HypothesisStatus` the registry guards --- so the durable
  record and the operational stage never disagree.
- **Transitions are reversible.** :meth:`ResearchEngine.demote` moves a deployed strategy back
  down the ladder (doc 08 §4.3); the lifecycle is not a one-way ratchet. This is the seam the
  decay-detection layer (doc 08 §8) drives.
- **Gate authority is inherited, never bypassed.** At a gated boundary the engine consults the
  injected :class:`~algroww.research.gates.PromotionGate` and advances *only* if the gate
  approves. A capital gate's requirement of a **human** approval and a **Risk consult** (doc 08
  §7.2/§7.3) is honoured because the engine passes the inputs straight through and obeys the
  gate's verdict --- it has no code path that post-processes an approval or overrides a Risk
  refusal. A rejected promotion is *held*, which is normal control flow, not an error.

The engine deliberately does **not** run backtests, compute metrics, or perform multiple-
testing arithmetic itself. Those are upstream evidence producers (docs 03, 11, and this
layer's own :mod:`~algroww.research.validation` and :mod:`~algroww.research.multiple_testing`);
their outputs arrive as the :class:`~algroww.research.gates.PromotionEvidence` a gate judges.
Keeping the engine a pure state-machine-plus-authority is what makes out-of-sample integrity
and multiple-testing accounting a *wiring* property (the evidence carries them) rather than
something re-implemented --- and therefore re-implementable wrongly --- here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from algroww.domain.risk import RiskVerdict
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId
from algroww.research.experiment import HypothesisRegistry, HypothesisStatus
from algroww.research.gates import Approval, GateDecision, PromotionEvidence, PromotionGate
from algroww.research.knowledge import FailureRecord, KnowledgeBase

# --- The fine-grained lifecycle stages (doc 08 §4.1) --------------------------


class LifecycleStage(StrEnum):
    """A hypothesis's position on the research ladder (doc 08 §4.1).

    The ladder from :attr:`IDEA` to :attr:`CONTINUOUS_MONITORING` is ordered by *increasing
    cost and realism* (doc 08 §4.2): each rung is a more expensive, more real test than the
    last, so cheap filters reject bad ideas before expensive ones are spent on them.
    :attr:`INVALIDATED` and :attr:`RETIRED` are the two terminal outcomes and are off the
    ladder.
    """

    IDEA = "idea"
    HYPOTHESIS = "hypothesis"
    FEATURE_ENGINEERING = "feature_engineering"
    HISTORICAL_VALIDATION = "historical_validation"
    WALK_FORWARD_VALIDATION = "walk_forward_validation"
    PAPER_TRADING = "paper_trading"
    SMALL_CAPITAL = "small_capital"
    PRODUCTION = "production"
    CONTINUOUS_MONITORING = "continuous_monitoring"
    INVALIDATED = "invalidated"
    RETIRED = "retired"


# The promotion ladder, in order. INVALIDATED and RETIRED are intentionally absent: they are
# terminal outcomes reached by dedicated transitions, not rungs one climbs.
_LADDER: tuple[LifecycleStage, ...] = (
    LifecycleStage.IDEA,
    LifecycleStage.HYPOTHESIS,
    LifecycleStage.FEATURE_ENGINEERING,
    LifecycleStage.HISTORICAL_VALIDATION,
    LifecycleStage.WALK_FORWARD_VALIDATION,
    LifecycleStage.PAPER_TRADING,
    LifecycleStage.SMALL_CAPITAL,
    LifecycleStage.PRODUCTION,
    LifecycleStage.CONTINUOUS_MONITORING,
)
_LADDER_INDEX: Mapping[LifecycleStage, int] = {stage: i for i, stage in enumerate(_LADDER)}

# A registered hypothesis enters the engine here: registration (doc 07 §6) is the act that
# turns an IDEA into a falsifiable HYPOTHESIS, so IDEA is never occupied operationally.
_ENTRY_STAGE = LifecycleStage.HYPOTHESIS

# The lowest rung a demotion may return to: "back to research" means back to a validation
# stage, never back to a mere idea (doc 08 §4.1, §8).
_DEMOTION_FLOOR_INDEX = _LADDER_INDEX[LifecycleStage.HISTORICAL_VALIDATION]

# The first rung at which real deployment begins; demotion, retirement, and (for paper) the
# "fails live-vs-expected" invalidation apply from here up.
_DEPLOYMENT_FLOOR_INDEX = _LADDER_INDEX[LifecycleStage.PAPER_TRADING]

# The projection from the fine-grained operational stage onto the coarse, durable status the
# registry guards (doc 07 §6.2). Several stages share a coarse status (all deployed stages are
# DEPLOYED); the projection is deliberately many-to-one because the registry records *how far*
# a hypothesis has come, while the engine tracks *exactly where* it is.
_STAGE_STATUS: Mapping[LifecycleStage, HypothesisStatus] = {
    LifecycleStage.IDEA: HypothesisStatus.PROPOSED,
    LifecycleStage.HYPOTHESIS: HypothesisStatus.PROPOSED,
    LifecycleStage.FEATURE_ENGINEERING: HypothesisStatus.PROPOSED,
    LifecycleStage.HISTORICAL_VALIDATION: HypothesisStatus.UNDER_VALIDATION,
    LifecycleStage.WALK_FORWARD_VALIDATION: HypothesisStatus.UNDER_VALIDATION,
    LifecycleStage.PAPER_TRADING: HypothesisStatus.VALIDATED,
    LifecycleStage.SMALL_CAPITAL: HypothesisStatus.DEPLOYED,
    LifecycleStage.PRODUCTION: HypothesisStatus.DEPLOYED,
    LifecycleStage.CONTINUOUS_MONITORING: HypothesisStatus.DEPLOYED,
    LifecycleStage.INVALIDATED: HypothesisStatus.INVALIDATED,
    LifecycleStage.RETIRED: HypothesisStatus.RETIRED,
}


# --- The recorded transition (every move is durable knowledge, doc 08 §4.3) ---


def ladder_rank(stage: LifecycleStage) -> int:
    """The stage's position on the promotion ladder (0 = idea), for ordering comparisons.

    Raises for a terminal outcome (:attr:`INVALIDATED` / :attr:`RETIRED`), which is off the
    ladder and has no rank.
    """
    rank = _LADDER_INDEX.get(stage)
    if rank is None:
        raise ContractViolation(f"{stage} is a terminal outcome and has no ladder rank")
    return rank


def stage_at_rank(rank: int) -> LifecycleStage:
    """The ladder stage at ``rank`` (inverse of :func:`ladder_rank`)."""
    if rank < 0 or rank >= len(_LADDER):
        raise ContractViolation(f"no ladder stage at rank {rank}")
    return _LADDER[rank]


def is_live_stage(stage: LifecycleStage) -> bool:
    """Whether a stage is *live* --- paper trading or beyond (under surveillance, doc 08 §8)."""
    return stage in _LADDER_INDEX and _LADDER_INDEX[stage] >= _DEPLOYMENT_FLOOR_INDEX


class TransitionKind(StrEnum):
    """What kind of lifecycle move a :class:`StageTransition` records."""

    ADMISSION = "admission"
    PROMOTION = "promotion"
    HOLD = "hold"
    DEMOTION = "demotion"
    INVALIDATION = "invalidation"
    RETIREMENT = "retirement"


@dataclass(frozen=True, slots=True)
class StageTransition:
    """The immutable record of one lifecycle move (doc 08 §4.3, §7.4).

    Fully self-describing: which hypothesis moved, from and to which stage, whether it actually
    advanced (a gated promotion that was refused *held*, so ``from_stage == to_stage`` and
    ``advanced`` is ``False``), the gate decision consulted (if the boundary was gated), and a
    human-readable reason. A ``HOLD`` is as much a recorded fact as an advancement --- "we
    tried to promote this and the gate refused" is exactly the knowledge doc 08 §7.4 wants
    durable.
    """

    hypothesis_id: HypothesisId
    kind: TransitionKind
    from_stage: LifecycleStage
    to_stage: LifecycleStage
    advanced: bool
    reason: str
    gate_decision: GateDecision | None = None


# --- The Research Engine ------------------------------------------------------


class ResearchEngine:
    """The lifecycle authority that drives hypotheses up (and down) the ladder (doc 08 §4).

    Construction wires the coarse-status registry (doc 07 §6), the per-boundary promotion gates
    (doc 08 §7, keyed by the *source* stage of each gated promotion --- unambiguous because each
    stage has exactly one rung above it), and, optionally, the knowledge base (doc 07 §7) into
    which invalidations deposit a durable :class:`~algroww.research.knowledge.FailureRecord`.

    A boundary absent from ``gates`` is an ungated ladder step (e.g. hypothesis -> feature
    engineering): the caller advances it by *choosing* :meth:`promote` (the upstream test
    passed) over :meth:`invalidate` (it failed). A boundary present in ``gates`` is judged by
    that gate against the supplied evidence, and advances only on the gate's approval.
    """

    def __init__(
        self,
        *,
        registry: HypothesisRegistry,
        gates: Mapping[LifecycleStage, PromotionGate] | None = None,
        knowledge: KnowledgeBase | None = None,
    ) -> None:
        self._registry = registry
        self._gates: dict[LifecycleStage, PromotionGate] = dict(gates or {})
        self._knowledge = knowledge
        self._stage: dict[HypothesisId, LifecycleStage] = {}
        self._log: list[StageTransition] = []
        self._validate_gate_placement()

    def _validate_gate_placement(self) -> None:
        """Refuse a gate wired to a stage that has no rung above it (construction is total)."""
        for source in self._gates:
            if source not in _LADDER_INDEX or _LADDER_INDEX[source] == len(_LADDER) - 1:
                raise ContractViolation(
                    f"gate wired to {source}, which has no promotion above it"
                )

    # -- Reads -----------------------------------------------------------------

    def stage_of(self, hypothesis_id: HypothesisId) -> LifecycleStage:
        """The hypothesis's current stage, admitting it at :attr:`HYPOTHESIS` on first sight.

        Refuses a hypothesis absent from the registry: registration precedes everything
        (doc 07 §6.4). A registered but not-yet-touched hypothesis is at the entry stage,
        because registration itself is the IDEA -> HYPOTHESIS step (doc 08 §4.1).
        """
        self._require_registered(hypothesis_id)
        stage = self._stage.get(hypothesis_id)
        if stage is None:
            self._stage[hypothesis_id] = _ENTRY_STAGE
            self._log.append(
                StageTransition(
                    hypothesis_id=hypothesis_id,
                    kind=TransitionKind.ADMISSION,
                    from_stage=LifecycleStage.IDEA,
                    to_stage=_ENTRY_STAGE,
                    advanced=True,
                    reason="registered hypothesis admitted to the lifecycle",
                )
            )
            return _ENTRY_STAGE
        return stage

    def history(self, hypothesis_id: HypothesisId) -> Sequence[StageTransition]:
        """Every recorded transition for one hypothesis, in order (doc 08 §4.3)."""
        return tuple(t for t in self._log if t.hypothesis_id == hypothesis_id)

    def transitions(self) -> Sequence[StageTransition]:
        """The full, ordered transition log across all hypotheses."""
        return tuple(self._log)

    # -- Promotion (up the ladder, one rung, gated where configured) -----------

    def promote(
        self,
        hypothesis_id: HypothesisId,
        *,
        evidence: PromotionEvidence | None = None,
        approval: Approval | None = None,
        risk_verdict: RiskVerdict | None = None,
    ) -> StageTransition:
        """Advance a hypothesis exactly one rung, if the boundary's gate approves (doc 08 §4, §7).

        The current stage must have a rung above it (a terminal or top-of-ladder hypothesis is
        refused with a :class:`ContractViolation` --- that is a structural misuse, not a
        research outcome). If the boundary is gated, the gate judges ``evidence`` (plus
        ``approval`` / ``risk_verdict`` for human-review and capital gates); the engine advances
        only on approval and *holds* otherwise. A hold is normal control flow: it returns a
        recorded, non-advancing :class:`StageTransition`, never an exception.
        """
        current = self.stage_of(hypothesis_id)
        target = self._rung_above(current)

        gate = self._gates.get(current)
        if gate is None:
            self._set_stage(hypothesis_id, target)
            return self._record(
                hypothesis_id,
                TransitionKind.PROMOTION,
                current,
                target,
                advanced=True,
                reason=f"ungated ladder step {current} -> {target}",
            )

        decision = gate.decide(
            evidence if evidence is not None else PromotionEvidence(),
            approval=approval,
            risk_verdict=risk_verdict,
        )
        if decision.approved:
            self._set_stage(hypothesis_id, target)
            return self._record(
                hypothesis_id,
                TransitionKind.PROMOTION,
                current,
                target,
                advanced=True,
                reason=f"gate '{gate.name}' approved promotion to {target}",
                gate_decision=decision,
            )
        return self._record(
            hypothesis_id,
            TransitionKind.HOLD,
            current,
            current,
            advanced=False,
            reason=f"gate '{gate.name}' held at {current}: " + "; ".join(decision.reasons),
            gate_decision=decision,
        )

    # -- Demotion (down the ladder, reversible, doc 08 §4.3 / §8) --------------

    def demote(
        self,
        hypothesis_id: HypothesisId,
        *,
        to_stage: LifecycleStage,
        reason: str,
    ) -> StageTransition:
        """Move a deployed strategy back down the ladder (doc 08 §4.3, §8).

        Demotion is a first-class, reversible transition --- the mechanism a decayed or
        misbehaving strategy uses to retreat to a cheaper, safer stage. The source must be a
        deployed/paper stage and the target a *strictly lower* stage no lower than historical
        validation ("back to research", never back to a mere idea). This is the seam the decay
        detector (doc 08 §8) drives.
        """
        current = self.stage_of(hypothesis_id)
        if _LADDER_INDEX.get(current, -1) < _DEPLOYMENT_FLOOR_INDEX:
            raise ContractViolation(
                f"cannot demote from {current}: only paper/deployed stages demote"
            )
        target_index = _LADDER_INDEX.get(to_stage, -1)
        if target_index < _DEMOTION_FLOOR_INDEX or target_index >= _LADDER_INDEX[current]:
            raise ContractViolation(
                f"illegal demotion {current} -> {to_stage}: target must be a lower "
                "validation-or-deployment stage"
            )
        if not reason.strip():
            raise ContractViolation("a demotion must carry a reason")
        self._set_stage(hypothesis_id, to_stage)
        return self._record(
            hypothesis_id,
            TransitionKind.DEMOTION,
            current,
            to_stage,
            advanced=True,
            reason=reason,
        )

    # -- Terminal outcomes -----------------------------------------------------

    def invalidate(
        self,
        hypothesis_id: HypothesisId,
        *,
        reason: str,
        evidence_runs: Sequence[RunId] = (),
    ) -> StageTransition:
        """Record a hypothesis as invalidated --- a normal, valuable research outcome (doc 08 §4).

        Invalidation is available from the research, validation, and paper stages (where a test
        can *fail*); capital stages do not invalidate --- they :meth:`demote` or :meth:`retire`,
        because a strategy that traded real capital is never retroactively "never true". When a
        knowledge base is wired and ``evidence_runs`` are supplied, a durable
        :class:`~algroww.research.knowledge.FailureRecord` is deposited so the dead end is
        preserved and queryable (doc 07 §7.4) --- failures are knowledge, never silently
        dropped.
        """
        current = self.stage_of(hypothesis_id)
        index = _LADDER_INDEX.get(current, -1)
        if index > _DEPLOYMENT_FLOOR_INDEX:
            raise ContractViolation(
                f"cannot invalidate from {current}: capital stages demote or retire"
            )
        if not reason.strip():
            raise ContractViolation("an invalidation must carry a reason")
        self._set_stage(hypothesis_id, LifecycleStage.INVALIDATED)
        transition = self._record(
            hypothesis_id,
            TransitionKind.INVALIDATION,
            current,
            LifecycleStage.INVALIDATED,
            advanced=True,
            reason=reason,
        )
        if self._knowledge is not None and evidence_runs:
            self._knowledge.record_failure(
                FailureRecord(
                    hypothesis_id=hypothesis_id,
                    summary=reason,
                    evidence_runs=tuple(evidence_runs),
                )
            )
        return transition

    def retire(self, hypothesis_id: HypothesisId, *, reason: str) -> StageTransition:
        """Permanently decommission a deployed strategy (doc 08 §4.1, §8).

        Retirement is the terminal counterpart of demotion for a strategy whose edge is gone
        for good --- reachable only from a paper/deployed stage. Re-exploring a retired idea is
        a *new* derived hypothesis (preserving lineage), never a reanimation of the terminal
        one.
        """
        current = self.stage_of(hypothesis_id)
        if _LADDER_INDEX.get(current, -1) < _DEPLOYMENT_FLOOR_INDEX:
            raise ContractViolation(
                f"cannot retire from {current}: only paper/deployed stages retire"
            )
        if not reason.strip():
            raise ContractViolation("a retirement must carry a reason")
        self._set_stage(hypothesis_id, LifecycleStage.RETIRED)
        return self._record(
            hypothesis_id,
            TransitionKind.RETIREMENT,
            current,
            LifecycleStage.RETIRED,
            advanced=True,
            reason=reason,
        )

    # -- Internals -------------------------------------------------------------

    def _require_registered(self, hypothesis_id: HypothesisId) -> None:
        if hypothesis_id not in self._registry:
            raise ContractViolation(
                f"hypothesis {hypothesis_id} is not registered; registration precedes "
                "every lifecycle action (doc 07 §6.4)"
            )

    def _rung_above(self, stage: LifecycleStage) -> LifecycleStage:
        index = _LADDER_INDEX.get(stage)
        if index is None:
            raise ContractViolation(
                f"cannot promote a {stage} hypothesis: it is a terminal outcome"
            )
        if index == len(_LADDER) - 1:
            raise ContractViolation(
                f"cannot promote from {stage}: it is the top of the ladder"
            )
        return _LADDER[index + 1]

    def _set_stage(self, hypothesis_id: HypothesisId, stage: LifecycleStage) -> None:
        """Record the new operational stage and project it onto the durable coarse status.

        ``set_status`` is a no-op when the coarse status is unchanged (several stages share
        one), and is a legal transition by construction of :data:`_STAGE_STATUS` and the
        ladder --- so this never raises for a move the engine itself permits.
        """
        self._stage[hypothesis_id] = stage
        self._registry.set_status(hypothesis_id, _STAGE_STATUS[stage])

    def _record(
        self,
        hypothesis_id: HypothesisId,
        kind: TransitionKind,
        from_stage: LifecycleStage,
        to_stage: LifecycleStage,
        *,
        advanced: bool,
        reason: str,
        gate_decision: GateDecision | None = None,
    ) -> StageTransition:
        transition = StageTransition(
            hypothesis_id=hypothesis_id,
            kind=kind,
            from_stage=from_stage,
            to_stage=to_stage,
            advanced=advanced,
            reason=reason,
            gate_decision=gate_decision,
        )
        self._log.append(transition)
        return transition
