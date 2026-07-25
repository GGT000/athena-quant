"""The Knowledge Base (doc 07 §7, §9): curated meaning built on the immutable ledger.

The ledger (built in Phase 1) records *what happened*; the Knowledge Base turns that raw
record into *cumulative understanding* — a queryable, connected layer of results-in-context,
observations, failures, deployed strategies, and the relationships among them. It is what
makes the constitution's "research compounds" claim concrete: nothing is lost, everything is
linked, and "have we tried this before?" is answerable.

Three invariants from doc 07 §7.3/§7.4 are enforced here as code:

- **It never contradicts the ledger.** Every curated claim references a ledger/registry entry
  that substantiates it, and the reference is checked at record time: you cannot contextualise
  a run absent from the ledger, cannot record a *failed* run as validated, and cannot let a
  failed run authorise a deployment. Facts (did this run fail?) are read *through* to the
  ledger, never re-stored — so the two can never drift.
- **It is never the source of truth.** The Knowledge Base is derived and curated on top of the
  ledger; on any conflict the ledger wins. This layer holds interpretation, not fact.
- **It never silently drops failures.** Failures and dead ends are recorded deliberately and
  are always queryable — they are among the most valuable entries because they are the most
  often lost, and there is no delete surface that could discard them.

Division of labour (doc 07 §9): this layer owns *storage, provenance, and retrieval*; Analytics
owns metric computation (doc 11); the Research Engine owns lifecycle status and experimental
design (doc 08). The Knowledge Base supplies comparable, connected records to both without
absorbing their responsibilities.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId, StrategyId, Symbol
from algroww.research.analytics import MetricId
from algroww.research.experiment import (
    ExperimentLedger,
    HypothesisRecord,
    HypothesisRegistry,
)


def _require_aware(moment: datetime, what: str) -> None:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ContractViolation(f"{what} must be timezone-aware")


def _require_non_empty(text: str, what: str) -> None:
    if not text.strip():
        raise ContractViolation(f"{what} must be non-empty")


# --- Curated vocabulary -------------------------------------------------------


class ResultVerdict(StrEnum):
    """What a run *meant* for its hypothesis (doc 07 §7.2) — interpretation, not fact."""

    VALIDATED = "validated"
    INVALIDATED = "invalidated"
    INCONCLUSIVE = "inconclusive"


class Robustness(StrEnum):
    """How robust the result was — orthogonal to whether it validated (doc 07 §7.2)."""

    ROBUST = "robust"
    FRAGILE = "fragile"
    UNKNOWN = "unknown"


class AuthorKind(StrEnum):
    """Who authored an observation — a researcher or an AI collaborator (doc 07 §8)."""

    RESEARCHER = "researcher"
    AI = "ai"


class NodeKind(StrEnum):
    """The kind of node a knowledge-graph link connects."""

    HYPOTHESIS = "hypothesis"
    RUN = "run"
    OBSERVATION = "observation"


class RelationshipKind(StrEnum):
    """The kind of edge in the knowledge graph (doc 07 §7.2 relationships)."""

    DERIVED_FROM = "derived_from"
    MOTIVATED_BY = "motivated_by"
    TESTED_BY = "tested_by"
    RELATED_TO = "related_to"


# --- Curated entries ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ResultInContext:
    """A run's *meaning*, linked to its hypothesis and its ledger record (doc 07 §7.2)."""

    run_id: RunId
    hypothesis_id: HypothesisId
    verdict: ResultVerdict
    robustness: Robustness
    summary: str

    def __post_init__(self) -> None:
        _require_non_empty(self.summary, "result summary")


@dataclass(frozen=True, slots=True)
class ResearchObservation:
    """A durable note a researcher or AI recorded while investigating (doc 07 §7.2).

    Attached to the hypotheses it concerns via ``subjects``. Observations are how tacit
    findings ("this factor decays sharply in high-volatility regimes") become permanent,
    queryable knowledge instead of fallible memory.
    """

    observation_id: str
    text: str
    author_kind: AuthorKind
    author: str
    created_at: datetime
    subjects: tuple[HypothesisId, ...] = ()

    def __post_init__(self) -> None:
        _require_non_empty(self.observation_id, "observation id")
        _require_non_empty(self.text, "observation text")
        _require_non_empty(self.author, "observation author")
        _require_aware(self.created_at, "observation created_at")


@dataclass(frozen=True, slots=True)
class FailureRecord:
    """A curated dead end — an invalidated hypothesis retained deliberately (doc 07 §7.2).

    References the ledger runs that evidenced the failure. Retained so the same ground is
    never re-explored unknowingly; there is no way to delete one.
    """

    hypothesis_id: HypothesisId
    summary: str
    evidence_runs: tuple[RunId, ...] = ()

    def __post_init__(self) -> None:
        _require_non_empty(self.summary, "failure summary")


@dataclass(frozen=True, slots=True)
class DeployedStrategyRecord:
    """What reached paper/live and which validated artifact authorised it (doc 07 §7.2).

    ``surveilled_metric`` names the headline :class:`~algroww.research.analytics.MetricId` the
    strategy was validated on --- the metric Live-vs-Expected Surveillance (doc 01 §4.19) must judge
    it by, so a strategy is never surveilled on a metric it was never validated against. It is
    optional because not every deployment record exists to be surveilled (a record may predate
    metric selection); a deployment without one is honestly *unmetriced* and skipped by the
    automated cycle rather than judged on an assumed metric.
    """

    strategy_id: StrategyId
    hypothesis_id: HypothesisId
    authorizing_run_id: RunId
    stage: str
    deployed_at: datetime
    surveilled_metric: MetricId | None = None

    def __post_init__(self) -> None:
        _require_non_empty(self.stage, "deployment stage")
        _require_aware(self.deployed_at, "deployment deployed_at")


@dataclass(frozen=True, slots=True)
class KnowledgeLink:
    """One edge in the knowledge graph (doc 07 §7.2 relationships)."""

    source_kind: NodeKind
    source_id: str
    target_kind: NodeKind
    target_id: str
    kind: RelationshipKind
    note: str = ""


@dataclass(frozen=True, slots=True)
class Lineage:
    """A hypothesis's ancestry and descendants in the registry lineage (doc 07 §9)."""

    hypothesis_id: HypothesisId
    ancestors: tuple[HypothesisId, ...]
    descendants: tuple[HypothesisId, ...]


# --- The Knowledge Base -------------------------------------------------------


class KnowledgeBase:
    """Curated meaning over the immutable ledger and registry (doc 07 §7).

    Holds read-only references to the ledger and registry (facts) and its own curated
    collections (meaning). Every ``record_*`` method validates that its claim is grounded in
    an existing ledger/registry entry before admitting it, so the curated layer can never
    contradict the record it is built on.
    """

    def __init__(self, ledger: ExperimentLedger, registry: HypothesisRegistry) -> None:
        self._ledger = ledger
        self._registry = registry
        self._results: list[ResultInContext] = []
        self._observations: dict[str, ResearchObservation] = {}
        self._failures: list[FailureRecord] = []
        self._deployments: dict[StrategyId, DeployedStrategyRecord] = {}
        self._links: list[KnowledgeLink] = []

    # -- recording (each grounded in the ledger/registry) --

    def record_result(self, result: ResultInContext) -> ResultInContext:
        if result.run_id not in self._ledger:
            raise ContractViolation(
                f"cannot contextualise run {result.run_id}: it is not in the ledger"
            )
        if result.hypothesis_id not in self._registry:
            raise ContractViolation(
                f"cannot contextualise against unregistered hypothesis {result.hypothesis_id}"
            )
        run = self._ledger.get(result.run_id)
        if run.hypothesis_id != result.hypothesis_id:
            raise ContractViolation(
                "result hypothesis does not match the run's recorded hypothesis"
            )
        if run.is_failure and result.verdict is ResultVerdict.VALIDATED:
            raise ContractViolation(
                "a failed run cannot be recorded as validated (would contradict the ledger)"
            )
        self._results.append(result)
        return result

    def record_observation(self, observation: ResearchObservation) -> ResearchObservation:
        if observation.observation_id in self._observations:
            raise ContractViolation(
                f"observation {observation.observation_id} is already recorded"
            )
        for subject in observation.subjects:
            if subject not in self._registry:
                raise ContractViolation(
                    f"observation subject {subject} is not a registered hypothesis"
                )
        self._observations[observation.observation_id] = observation
        return observation

    def record_failure(self, failure: FailureRecord) -> FailureRecord:
        if failure.hypothesis_id not in self._registry:
            raise ContractViolation(
                f"cannot record a failure for unregistered hypothesis {failure.hypothesis_id}"
            )
        for run_id in failure.evidence_runs:
            if run_id not in self._ledger:
                raise ContractViolation(
                    f"failure evidence run {run_id} is not in the ledger"
                )
        self._failures.append(failure)
        return failure

    def record_deployment(
        self, deployment: DeployedStrategyRecord
    ) -> DeployedStrategyRecord:
        if deployment.hypothesis_id not in self._registry:
            raise ContractViolation(
                f"cannot deploy against unregistered hypothesis {deployment.hypothesis_id}"
            )
        if deployment.authorizing_run_id not in self._ledger:
            raise ContractViolation(
                f"authorising run {deployment.authorizing_run_id} is not in the ledger"
            )
        if self._ledger.get(deployment.authorizing_run_id).is_failure:
            raise ContractViolation(
                "a failed run cannot authorise a deployment"
            )
        if deployment.strategy_id in self._deployments:
            raise ContractViolation(
                f"strategy {deployment.strategy_id} already has a deployment record"
            )
        self._deployments[deployment.strategy_id] = deployment
        return deployment

    def link(self, link: KnowledgeLink) -> KnowledgeLink:
        self._require_node(link.source_kind, link.source_id)
        self._require_node(link.target_kind, link.target_id)
        self._links.append(link)
        return link

    # -- querying (doc 07 §9) --

    def results_for(self, hypothesis_id: HypothesisId) -> Sequence[ResultInContext]:
        return tuple(r for r in self._results if r.hypothesis_id == hypothesis_id)

    def observations_for(
        self, hypothesis_id: HypothesisId
    ) -> Sequence[ResearchObservation]:
        return tuple(
            obs for obs in self._observations.values() if hypothesis_id in obs.subjects
        )

    def failures(self) -> Sequence[FailureRecord]:
        """Every curated dead end — retained and always queryable (doc 07 §7.4)."""
        return tuple(self._failures)

    def is_dead_end(self, hypothesis_id: HypothesisId) -> bool:
        return any(f.hypothesis_id == hypothesis_id for f in self._failures)

    def deployments(self) -> Sequence[DeployedStrategyRecord]:
        return tuple(self._deployments.values())

    def deployment_of(self, strategy_id: StrategyId) -> DeployedStrategyRecord | None:
        """The deployment record for a strategy, or ``None`` if it is not deployed (doc 07 §7.2).

        Live-vs-Expected Surveillance (doc 01 §4.19) resolves a deployed strategy's authorising
        run through this lookup; ``None`` is the honest "not deployed" answer, never an error the
        caller must catch to distinguish absence from failure.
        """
        return self._deployments.get(strategy_id)

    def links_from(self, kind: NodeKind, node_id: str) -> Sequence[KnowledgeLink]:
        return tuple(
            link
            for link in self._links
            if link.source_kind is kind and link.source_id == node_id
        )

    def lineage_of(self, hypothesis_id: HypothesisId) -> Lineage:
        """Follow the registry lineage: ancestors (root→parent) and descendants."""

        record = self._registry.get(hypothesis_id)
        ancestors: list[HypothesisId] = []
        seen = {record.hypothesis_id}
        cursor = record
        while cursor.parent_id is not None:
            if cursor.parent_id in seen:
                raise ContractViolation("hypothesis lineage contains a cycle")
            cursor = self._registry.get(cursor.parent_id)
            ancestors.append(cursor.hypothesis_id)
            seen.add(cursor.hypothesis_id)
        ancestors.reverse()  # root first
        descendants = self._registry.descendants(hypothesis_id)
        return Lineage(
            hypothesis_id=hypothesis_id,
            ancestors=tuple(ancestors),
            descendants=descendants,
        )

    def have_we_tried(
        self,
        *,
        statement_contains: str | None = None,
        universe: Sequence[Symbol] | None = None,
    ) -> Sequence[HypothesisRecord]:
        """Answer "have we tried this?" over the registered record (doc 07 §9).

        Filters (AND-combined) by a case-insensitive substring of the hypothesis statement
        and/or by whether any recorded run for the hypothesis covered the requested universe.
        Searches only what was actually registered/recorded — it never guesses.
        """

        wanted_universe = set(universe) if universe else None
        needle = statement_contains.lower().strip() if statement_contains else None
        matches: list[HypothesisRecord] = []
        for record in self._registry.all():
            if needle is not None and needle not in record.statement.lower():
                continue
            if wanted_universe is not None and not self._tested_on_universe(
                record.hypothesis_id, wanted_universe
            ):
                continue
            matches.append(record)
        return tuple(sorted(matches, key=lambda r: r.hypothesis_id.value))

    # -- internals --

    def _tested_on_universe(
        self, hypothesis_id: HypothesisId, wanted: set[Symbol]
    ) -> bool:
        for run in self._ledger.for_hypothesis(hypothesis_id):
            if wanted <= set(run.configuration.universe):
                return True
        return False

    def _require_node(self, kind: NodeKind, node_id: str) -> None:
        if kind is NodeKind.HYPOTHESIS:
            if HypothesisId(node_id) not in self._registry:
                raise ContractViolation(f"link endpoint hypothesis {node_id} is not registered")
        elif kind is NodeKind.RUN:
            if RunId(node_id) not in self._ledger:
                raise ContractViolation(f"link endpoint run {node_id} is not in the ledger")
        elif node_id not in self._observations:
            raise ContractViolation(f"link endpoint observation {node_id} is not recorded")
