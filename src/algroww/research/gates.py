"""Promotion gates (doc 08 §7): the checkpoints that make the lifecycle disciplined.

A promotion gate is the checkpoint between two lifecycle stages. Gates are what make the
progression from idea to capital *disciplined* rather than aspirational, and this module
encodes the constitution's hardest safety line as code:

- **Explicit, recorded criteria (doc 08 §7.1).** A gate evaluates named criteria against the
  recorded evidence (out-of-sample performance, robustness, multiple-testing-adjusted
  significance, live-vs-expected agreement) and returns a fully self-describing
  :class:`GateDecision` — every criterion's result, the authority outcome, the Risk verdict —
  so *why* a strategy advanced (or was held) is itself durable knowledge (§7.4).
- **Capital-affecting gates are human-approved (doc 08 §7.2).** The gates that commit real
  capital require an explicit **human** approval and a **Risk Engine consult**. The Research
  Engine may *present* evidence and *enforce* criteria but can **never auto-approve** a
  capital transition, and AI assistants may **never** approve one at all. A capital gate given
  an AI actor, a missing approval, or a missing Risk consult **fails closed** (§10).
- **Gates consult Risk, never relax it (doc 08 §7.3).** The independent Risk Engine (doc 05)
  produces a binding verdict; the gate *consumes* it and has no power to override a refusal —
  risk independence is preserved through the promotion path exactly as through execution.

The gate is a pure decision function over recorded inputs: it embeds no strategy, portfolio,
or risk logic (the Risk verdict is handed in), and it performs no I/O. Recording the decision
is the Research Engine's and knowledge base's job (docs 08 §9, 07 §7).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, runtime_checkable

from algroww.domain.risk import RiskVerdict
from algroww.foundation.core.errors import ContractViolation
from algroww.research.multiple_testing import MultipleTestingVerdict

# --- Who may approve (the human/AI distinction the constitution draws) --------


class ApprovalActorKind(StrEnum):
    """The kind of agent recording an approval (doc 08 §7.2, doc 10)."""

    HUMAN = "human"
    AI = "ai"


@dataclass(frozen=True, slots=True)
class ApprovalActor:
    """Who is recording an approval — a named human or AI agent."""

    kind: ApprovalActorKind
    name: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ContractViolation("approval actor name must be non-empty")


@dataclass(frozen=True, slots=True)
class Approval:
    """A recorded approval of a promotion (doc 08 §7.2).

    Carries the actor, when it was granted, and a rationale note. The gate — not this
    value — enforces that a capital transition's approval comes from a *human*; an
    :class:`Approval` can name any actor, and the gate is the authority that refuses a
    non-human one.
    """

    actor: ApprovalActor
    approved_at: datetime
    note: str

    def __post_init__(self) -> None:
        if self.approved_at.tzinfo is None or self.approved_at.tzinfo.utcoffset(
            self.approved_at
        ) is None:
            raise ContractViolation("approval timestamp must be timezone-aware")
        if not self.note.strip():
            raise ContractViolation("approval note must be non-empty")


# --- The evidence a gate judges -----------------------------------------------


@dataclass(frozen=True, slots=True)
class PromotionEvidence:
    """The recorded evidence a gate evaluates its criteria against (doc 08 §7.1).

    ``metrics`` holds named out-of-sample / live signals computed by Analytics (doc 11) —
    e.g. ``"sharpe"``, ``"oos_return"``, ``"live_vs_expected"``. ``multiple_testing`` is the
    breadth-adjusted significance verdict (doc 08 §6), if one was produced. The gate reads
    only what it is given; a criterion that needs a signal absent from the evidence fails
    closed rather than assuming it (§10).
    """

    metrics: Mapping[str, Decimal] = field(default_factory=dict)
    multiple_testing: MultipleTestingVerdict | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "metrics", dict(self.metrics))


@dataclass(frozen=True, slots=True)
class CriterionResult:
    """One criterion's verdict — met or not, with a human-readable reason."""

    criterion: str
    met: bool
    reason: str


@runtime_checkable
class GateCriterion(Protocol):
    """An explicit, recorded criterion a hypothesis must meet to advance (doc 08 §7.1)."""

    @property
    def name(self) -> str: ...

    def evaluate(self, evidence: PromotionEvidence) -> CriterionResult: ...


@dataclass(frozen=True, slots=True)
class MetricThreshold:
    """Require a named evidence metric to meet a minimum (higher-is-better).

    An absent metric is *not* a pass: it yields an unmet result with an explicit
    "unavailable" reason, so a gate never advances on evidence it does not have.
    """

    metric: str
    minimum: Decimal

    @property
    def name(self) -> str:
        return f"metric:{self.metric}>={self.minimum}"

    def evaluate(self, evidence: PromotionEvidence) -> CriterionResult:
        value = evidence.metrics.get(self.metric)
        if value is None:
            return CriterionResult(
                criterion=self.name,
                met=False,
                reason=f"metric {self.metric!r} is unavailable in the evidence",
            )
        met = value >= self.minimum
        verb = "meets" if met else "is below"
        return CriterionResult(
            criterion=self.name,
            met=met,
            reason=f"{self.metric}={value} {verb} the {self.minimum} bar",
        )


@dataclass(frozen=True, slots=True)
class MultipleTestingCleared:
    """Require the multiple-testing-adjusted significance bar to be cleared (doc 08 §6)."""

    @property
    def name(self) -> str:
        return "multiple-testing-cleared"

    def evaluate(self, evidence: PromotionEvidence) -> CriterionResult:
        verdict = evidence.multiple_testing
        if verdict is None:
            return CriterionResult(
                criterion=self.name,
                met=False,
                reason="no multiple-testing verdict was supplied",
            )
        return CriterionResult(criterion=self.name, met=verdict.passed, reason=verdict.reason)


# --- The gate decision --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GateDecision:
    """The recorded outcome of a promotion gate (doc 08 §7.1, §7.4).

    Fully self-describing: every criterion's result, whether authority was satisfied, the
    Risk verdict consulted (if any), the approval used (if any), and the composed reasons for
    approval or refusal. This is what lets the researcher later ask "why did we deploy this?"
    and get an honest, auditable answer.
    """

    gate_name: str
    approved: bool
    criteria_results: tuple[CriterionResult, ...]
    authority_satisfied: bool
    reasons: tuple[str, ...]
    risk_verdict: RiskVerdict | None = None
    approval: Approval | None = None


class PromotionGate:
    """A checkpoint between two lifecycle stages (doc 08 §7).

    A gate has named ``criteria`` and two authority requirements: whether a human approval is
    required, and whether a Risk consult is required. A *capital* gate requires both; a
    *human-review* gate requires only approval; an *automatic* gate requires neither. Use the
    :meth:`automatic`, :meth:`human_review`, and :meth:`capital` constructors rather than the
    raw flags, so the intent is explicit at the call site.
    """

    def __init__(
        self,
        *,
        name: str,
        criteria: Sequence[GateCriterion],
        requires_human_approval: bool,
        requires_risk_consult: bool,
    ) -> None:
        if not name.strip():
            raise ContractViolation("gate name must be non-empty")
        self._name = name
        self._criteria = tuple(criteria)
        self._requires_human_approval = requires_human_approval
        self._requires_risk_consult = requires_risk_consult

    @classmethod
    def automatic(cls, name: str, criteria: Sequence[GateCriterion]) -> PromotionGate:
        return cls(
            name=name,
            criteria=criteria,
            requires_human_approval=False,
            requires_risk_consult=False,
        )

    @classmethod
    def human_review(cls, name: str, criteria: Sequence[GateCriterion]) -> PromotionGate:
        return cls(
            name=name,
            criteria=criteria,
            requires_human_approval=True,
            requires_risk_consult=False,
        )

    @classmethod
    def capital(cls, name: str, criteria: Sequence[GateCriterion]) -> PromotionGate:
        return cls(
            name=name,
            criteria=criteria,
            requires_human_approval=True,
            requires_risk_consult=True,
        )

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_capital(self) -> bool:
        return self._requires_risk_consult

    def decide(
        self,
        evidence: PromotionEvidence,
        *,
        approval: Approval | None = None,
        risk_verdict: RiskVerdict | None = None,
    ) -> GateDecision:
        """Decide whether to advance, failing closed on any uncertainty (doc 08 §10).

        The decision is total: every criterion is evaluated (so the record is complete even
        when the first one fails), then the authority requirements are checked. A capital
        gate refuses on a missing/AI approval, a missing Risk consult, or a Risk *refusal* —
        none of which the gate can override.
        """

        criteria_results = tuple(criterion.evaluate(evidence) for criterion in self._criteria)
        reasons: list[str] = []

        criteria_met = all(result.met for result in criteria_results)
        if not criteria_met:
            reasons.extend(
                result.reason for result in criteria_results if not result.met
            )

        # Risk consult (capital gates): unavailable or refusing Risk fails closed, and the
        # gate has no power to override a refusal (risk independence, doc 08 §7.3).
        risk_ok = True
        if self._requires_risk_consult:
            if risk_verdict is None:
                risk_ok = False
                reasons.append("capital gate requires a Risk consult but none was supplied")
            elif not risk_verdict.is_approved:
                risk_ok = False
                reasons.append(
                    "Risk Engine refused the promotion; a gate cannot override risk: "
                    + "; ".join(risk_verdict.reasons)
                )

        # Human approval (capital and human-review gates): absent or non-human fails closed.
        approval_ok = True
        if self._requires_human_approval:
            if approval is None:
                approval_ok = False
                reasons.append("gate requires a recorded human approval but none was supplied")
            elif approval.actor.kind is not ApprovalActorKind.HUMAN:
                approval_ok = False
                reasons.append(
                    f"only a human may approve this gate; {approval.actor.kind} approvals "
                    "are refused"
                )

        authority_satisfied = risk_ok and approval_ok
        approved = criteria_met and authority_satisfied
        if approved:
            reasons.append("all criteria met and required authority satisfied")

        return GateDecision(
            gate_name=self._name,
            approved=approved,
            criteria_results=criteria_results,
            authority_satisfied=authority_satisfied,
            reasons=tuple(reasons),
            risk_verdict=risk_verdict,
            approval=approval,
        )
