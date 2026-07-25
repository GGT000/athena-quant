"""The Experiment & Knowledge layer (doc 07): the immutable record research compounds on.

This layer is the point of Algroww (doc 07 §1): it turns individual runs into permanent,
reproducible, connected knowledge. It has three concrete contracts, each enforcing one of
the layer's invariants as code:

- **The Run Record (doc 07 §4.3).** A complete, *self-describing* capture of one run —
  identity/lineage, data provenance, code provenance, configuration, seeds, output
  substrate, environment fingerprint, and its own schema version. It carries everything
  needed to regenerate and understand the result, and depends on no external mutable state
  to be interpreted. Provenance is by *versioned reference*, never a mutable "latest"
  pointer (doc 07 §4.4).
- **The Experiment Ledger (doc 07 §4).** An immutable, append-only store: a published
  record is never edited or deleted, a re-run produces a *new* record, and a correction is a
  *new* record that references what it supersedes. Failed runs are first-class and retained
  (doc 07 §4.4). It has no update or delete surface at all — immutability is enforced by
  construction, not by convention.
- **The Hypothesis Registry (doc 07 §6).** Research begins with a *registered hypothesis*;
  no run may be ledgered against an unregistered hypothesis (doc 07 §6.4). Hypothesis status
  evolves through a guarded lifecycle; the registry records that lineage.

The :class:`ExperimentManager` is the *only writer* of the ledger (doc 07 §3) and the read
facade for querying/comparison (doc 07 §9). It orchestrates capture — validating hypothesis
gating and completeness — and never runs experiments, computes metrics, or makes lifecycle
decisions (those belong to the engines, Analytics, and the Research Engine respectively).

The output substrate a Run Record carries *is* an Analytics :class:`RunSubstrate`
(doc 11 §1): the ledger stores fact (positions/cash timeline, orders, fills, verdicts), and
Analytics computes versioned metrics on top of it. This is the seam that keeps metric
definitions evolvable while the record stays immutable.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from algroww.domain.risk import RiskVerdict
from algroww.execution.broker import Fill, Order
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId, Symbol
from algroww.research.analytics import EquityPoint

# The current Run Record schema version (doc 07 §4.3). Every record carries the
# version of the schema that produced it, so records stay interpretable as the
# structure evolves — schema evolution never orphans old records.
RUN_RECORD_SCHEMA_VERSION = "1.0"

# A mutable-reference sentinel that provenance must never use (doc 07 §4.4): inputs
# are referenced by versioned handles, never a "latest" pointer that can silently drift.
_FORBIDDEN_VERSION = "latest"


def _reject_mutable_version(value: str, what: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ContractViolation(f"{what} must be a non-empty versioned reference")
    if cleaned.lower() == _FORBIDDEN_VERSION:
        raise ContractViolation(
            f"{what} must be a versioned reference, not the mutable pointer '{value}'"
        )
    return cleaned


def _require_aware(moment: datetime, what: str) -> None:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ContractViolation(f"{what} must be timezone-aware")


# --- Provenance value types (doc 07 §4.3) ------------------------------------


@dataclass(frozen=True, slots=True)
class DataProvenance:
    """The exact historical data view a run consumed (doc 07 §4.3).

    A *versioned* snapshot reference plus the event-time range and the as-of
    knowledge-time bound ``K`` consumed, so the identical view is reconstructable
    even after later data corrections (relying on doc 02's bitemporal store). The
    snapshot reference may not be a mutable "latest" pointer.
    """

    snapshot_id: str
    event_time_start: datetime
    event_time_end: datetime
    as_of: datetime

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "snapshot_id", _reject_mutable_version(self.snapshot_id, "data snapshot_id")
        )
        _require_aware(self.event_time_start, "event_time_start")
        _require_aware(self.event_time_end, "event_time_end")
        _require_aware(self.as_of, "as_of")
        if self.event_time_end < self.event_time_start:
            raise ContractViolation("event_time_end cannot precede event_time_start")


@dataclass(frozen=True, slots=True)
class CodeProvenance:
    """The exact versions of every result-affecting component (doc 07 §4.3).

    Maps component name (engine, strategy, features, portfolio, risk, cost,
    slippage) to a versioned reference, plus an optional trained-model artifact
    reference for ML strategies (doc 09 §8.2). Empty maps and mutable "latest"
    versions are refused — an unversioned input cannot reproduce a run.
    """

    component_versions: Mapping[str, str]
    model_artifact: str | None = None

    def __post_init__(self) -> None:
        if not self.component_versions:
            raise ContractViolation("code provenance must name at least one component version")
        cleaned = {
            name: _reject_mutable_version(version, f"component version for {name!r}")
            for name, version in self.component_versions.items()
        }
        object.__setattr__(self, "component_versions", dict(cleaned))
        if self.model_artifact is not None:
            object.__setattr__(
                self,
                "model_artifact",
                _reject_mutable_version(self.model_artifact, "model_artifact"),
            )


@dataclass(frozen=True, slots=True)
class RunConfiguration:
    """The full run configuration (doc 07 §4.3).

    The universe traded and the free-form parameter set — window, rebalance cadence,
    cost/slippage/fill model parameters, decision/execution conventions. Held as
    fact so the run is fully specified by the record alone.
    """

    universe: Sequence[Symbol]
    parameters: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.universe:
            raise ContractViolation("run configuration must name a non-empty universe")
        object.__setattr__(self, "universe", tuple(self.universe))
        object.__setattr__(self, "parameters", dict(self.parameters))


@dataclass(frozen=True, slots=True)
class EnvironmentFingerprint:
    """Enough of the execution environment to explain determinism differences (doc 07 §4.3).

    Dependency versions and a platform descriptor — not for reproduction inputs
    (those are in data/code provenance), but to diagnose any environment-driven
    divergence in an otherwise deterministic run.
    """

    dependencies: Mapping[str, str]
    platform: str

    def __post_init__(self) -> None:
        if not self.platform.strip():
            raise ContractViolation("environment platform must be non-empty")
        object.__setattr__(self, "dependencies", dict(self.dependencies))


@dataclass(frozen=True, slots=True)
class RunOutputs:
    """The result *substrate* a run produced — fact, not metrics (doc 07 §4.3).

    The positions/cash timeline (as an equity curve), the orders placed, the fills
    received (each carrying its statutory charges), and the risk verdicts issued.
    This is exactly the raw material Analytics needs; it deliberately holds *no
    computed metrics*, because metric definitions evolve while the substrate is fact
    (doc 07 §4.3, doc 11 §1).

    It conforms to Analytics' :class:`~algroww.research.analytics.RunSubstrate` read
    contract (``equity_curve`` and ``fills``), so a ledgered record is directly
    analyzable without any adapter.
    """

    equity_points: Sequence[EquityPoint]
    orders: Sequence[Order] = field(default_factory=tuple)
    fills_produced: Sequence[Fill] = field(default_factory=tuple)
    risk_verdicts: Sequence[RiskVerdict] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "equity_points",
            tuple(sorted(self.equity_points, key=lambda point: point.at)),
        )
        object.__setattr__(self, "orders", tuple(self.orders))
        object.__setattr__(self, "fills_produced", tuple(self.fills_produced))
        object.__setattr__(self, "risk_verdicts", tuple(self.risk_verdicts))

    def equity_curve(self) -> Sequence[EquityPoint]:
        return self.equity_points

    def fills(self) -> Sequence[Fill]:
        return self.fills_produced


# --- The Run Record (doc 07 §4.3) --------------------------------------------


@dataclass(frozen=True, slots=True)
class RunRecord:
    """A complete, self-describing capture of one run (doc 07 §4.3).

    Immutable (frozen) and validated at construction: it either carries every
    reproducibility input (data, code, configuration, seeds, outputs, environment,
    schema version) or it cannot be built — there is no partially-populated record.
    ``parent_id`` links a run to its sweep/validation group; ``supersedes`` links a
    correction to the record it replaces; ``is_failure`` marks a poor/failed run,
    which is a first-class, retained record (doc 07 §4.4).
    """

    run_id: RunId
    hypothesis_id: HypothesisId
    data: DataProvenance
    code: CodeProvenance
    configuration: RunConfiguration
    seeds: Mapping[str, int]
    outputs: RunOutputs
    environment: EnvironmentFingerprint
    schema_version: str = RUN_RECORD_SCHEMA_VERSION
    parent_id: RunId | None = None
    supersedes: RunId | None = None
    is_failure: bool = False

    def __post_init__(self) -> None:
        if not self.schema_version.strip():
            raise ContractViolation("run record schema_version must be non-empty")
        object.__setattr__(self, "seeds", dict(self.seeds))

    @property
    def reproduction_key(self) -> tuple[object, ...]:
        """A stable digest of every reproducibility input (doc 07 §5).

        Two records with identical data, code, configuration, and seeds share a
        reproduction key — the operational statement of "regenerate from record →
        identical result". Outputs and lineage are deliberately excluded: they are
        *products* of the inputs, not inputs. Changing a seed or a code version
        changes the key.
        """
        return (
            self.data.snapshot_id,
            self.data.event_time_start,
            self.data.event_time_end,
            self.data.as_of,
            tuple(sorted(self.code.component_versions.items())),
            self.code.model_artifact,
            tuple(symbol.value for symbol in self.configuration.universe),
            tuple(sorted(self.configuration.parameters.items())),
            tuple(sorted(self.seeds.items())),
            self.schema_version,
        )


# --- The Hypothesis Registry (doc 07 §6) -------------------------------------


class HypothesisOrigin(StrEnum):
    """Where a research idea came from (doc 07 §6.2)."""

    RESEARCHER = "researcher"
    LITERATURE = "literature"
    AI = "ai"
    OBSERVATION = "observation"


class HypothesisStatus(StrEnum):
    """A hypothesis's position in the research lifecycle (doc 07 §6.2, doc 08).

    Status is *owned operationally* by the Research Engine and *recorded* here. The
    registry guards the legal transitions so the lifecycle cannot be corrupted, but
    it makes no promotion decision itself.
    """

    PROPOSED = "proposed"
    UNDER_VALIDATION = "under_validation"
    VALIDATED = "validated"
    INVALIDATED = "invalidated"
    DEPLOYED = "deployed"
    RETIRED = "retired"


# The legal status transitions (doc 07 §6.2, doc 08 §4.3). Promotions climb one rung at a
# time; demotions are reversible (a validated idea can return to research, a deployed idea can
# have capital withdrawn) because the lifecycle is deliberately not a one-way ratchet. Only
# INVALIDATED and RETIRED are terminal.
_LEGAL_TRANSITIONS: Mapping[HypothesisStatus, frozenset[HypothesisStatus]] = {
    HypothesisStatus.PROPOSED: frozenset(
        {HypothesisStatus.UNDER_VALIDATION, HypothesisStatus.INVALIDATED}
    ),
    HypothesisStatus.UNDER_VALIDATION: frozenset(
        {HypothesisStatus.VALIDATED, HypothesisStatus.INVALIDATED}
    ),
    HypothesisStatus.VALIDATED: frozenset(
        {
            HypothesisStatus.DEPLOYED,
            HypothesisStatus.UNDER_VALIDATION,
            HypothesisStatus.RETIRED,
            HypothesisStatus.INVALIDATED,
        }
    ),
    HypothesisStatus.DEPLOYED: frozenset(
        {
            HypothesisStatus.VALIDATED,
            HypothesisStatus.UNDER_VALIDATION,
            HypothesisStatus.RETIRED,
        }
    ),
    HypothesisStatus.INVALIDATED: frozenset(),
    HypothesisStatus.RETIRED: frozenset(),
}


@dataclass(frozen=True, slots=True)
class HypothesisRecord:
    """One research idea recorded *as a falsifiable hypothesis* (doc 07 §6.2).

    Carries the economic claim, where the idea came from, its current lifecycle
    status, and its lineage (the hypothesis it derived from). Registering this
    *before* testing is the honesty mechanism that defeats hindsight rationalization
    (doc 07 §6.3).
    """

    hypothesis_id: HypothesisId
    statement: str
    origin: HypothesisOrigin
    status: HypothesisStatus = HypothesisStatus.PROPOSED
    parent_id: HypothesisId | None = None

    def __post_init__(self) -> None:
        if not self.statement.strip():
            raise ContractViolation("hypothesis statement must be non-empty")


class HypothesisRegistry:
    """The record of every hypothesis, its status, and its lineage (doc 07 §6).

    Registration is required before a hypothesis can be tested; status evolves only
    through legal transitions. The registry records lineage but makes no promotion
    decision (that is the Research Engine's, doc 08).
    """

    def __init__(self) -> None:
        self._records: dict[HypothesisId, HypothesisRecord] = {}

    def register(self, record: HypothesisRecord) -> None:
        if record.hypothesis_id in self._records:
            raise ContractViolation(
                f"hypothesis {record.hypothesis_id} is already registered"
            )
        if record.parent_id is not None and record.parent_id not in self._records:
            raise ContractViolation(
                f"parent hypothesis {record.parent_id} is not registered"
            )
        self._records[record.hypothesis_id] = record

    def get(self, hypothesis_id: HypothesisId) -> HypothesisRecord:
        record = self._records.get(hypothesis_id)
        if record is None:
            raise ContractViolation(f"no hypothesis registered under {hypothesis_id}")
        return record

    def __contains__(self, hypothesis_id: HypothesisId) -> bool:
        return hypothesis_id in self._records

    def set_status(self, hypothesis_id: HypothesisId, status: HypothesisStatus) -> HypothesisRecord:
        """Advance a hypothesis to ``status``, refusing an illegal transition."""
        record = self.get(hypothesis_id)
        if status == record.status:
            return record
        if status not in _LEGAL_TRANSITIONS[record.status]:
            raise ContractViolation(
                f"illegal hypothesis transition {record.status} -> {status}"
            )
        updated = HypothesisRecord(
            hypothesis_id=record.hypothesis_id,
            statement=record.statement,
            origin=record.origin,
            status=status,
            parent_id=record.parent_id,
        )
        self._records[hypothesis_id] = updated
        return updated

    def all(self) -> Sequence[HypothesisRecord]:
        return tuple(self._records.values())

    def descendants(self, hypothesis_id: HypothesisId) -> tuple[HypothesisId, ...]:
        """Every hypothesis transitively derived from ``hypothesis_id`` (doc 07 §6).

        A breadth-first closure over ``parent_id`` links, returned sorted by id and
        excluding the root itself. The registry owns lineage, so this traversal lives
        here once and is consumed by both the Knowledge Base's lineage view and the
        multiple-testing accountant's family-breadth measure, rather than being
        re-implemented at each call site.
        """

        all_records = tuple(self._records.values())
        found: set[HypothesisId] = set()
        frontier = {hypothesis_id}
        while frontier:
            nxt: set[HypothesisId] = set()
            for record in all_records:
                if (
                    record.parent_id in frontier
                    and record.hypothesis_id not in found
                    and record.hypothesis_id != hypothesis_id
                ):
                    found.add(record.hypothesis_id)
                    nxt.add(record.hypothesis_id)
            frontier = nxt
        return tuple(sorted(found, key=lambda hid: hid.value))


# --- The Experiment Ledger (doc 07 §4) ---------------------------------------


class ExperimentLedger:
    """An immutable, append-only store of run records (doc 07 §4).

    The store has no update or delete surface at all: :meth:`append` is the only
    mutation, and it refuses to overwrite a published record. Corrections are new
    records that reference what they supersede. Reads never mutate. This is the
    source of truth on conflict (doc 07 §7.3, §10).
    """

    def __init__(self) -> None:
        self._records: dict[RunId, RunRecord] = {}
        self._order: list[RunId] = []

    def append(self, record: RunRecord) -> RunRecord:
        """Store a new record, refusing to overwrite or dangle a reference."""
        if record.run_id in self._records:
            raise ContractViolation(
                f"run {record.run_id} is already published; records are immutable"
            )
        if record.supersedes is not None and record.supersedes not in self._records:
            raise ContractViolation(
                f"superseded run {record.supersedes} is not in the ledger"
            )
        if record.parent_id is not None and record.parent_id not in self._records:
            raise ContractViolation(f"parent run {record.parent_id} is not in the ledger")
        self._records[record.run_id] = record
        self._order.append(record.run_id)
        return record

    def get(self, run_id: RunId) -> RunRecord:
        record = self._records.get(run_id)
        if record is None:
            raise ContractViolation(f"no run recorded under {run_id}")
        return record

    def __contains__(self, run_id: RunId) -> bool:
        return run_id in self._records

    def all(self) -> Sequence[RunRecord]:
        """Every record, in append order (append-only history)."""
        return tuple(self._records[run_id] for run_id in self._order)

    def for_hypothesis(self, hypothesis_id: HypothesisId) -> Sequence[RunRecord]:
        return tuple(r for r in self.all() if r.hypothesis_id == hypothesis_id)

    def failures(self) -> Sequence[RunRecord]:
        """Every failed run — retained and queryable (doc 07 §4.4, §10)."""
        return tuple(r for r in self.all() if r.is_failure)

    def corrections_of(self, run_id: RunId) -> Sequence[RunRecord]:
        """Records that supersede ``run_id`` — the correction lineage (doc 07 §4.4)."""
        return tuple(r for r in self.all() if r.supersedes == run_id)


# --- The Experiment Manager (the only writer, doc 07 §3, §9) -----------------


class ExperimentManager:
    """Orchestrates capture and exposes querying — the ledger's only writer (doc 07 §3).

    It validates two things before a record is admitted: the run's hypothesis is
    registered (doc 07 §6.4), and — because the Run Record validates its own
    completeness at construction — that a re-run/correction references existing
    records. It never runs experiments, computes metrics, or decides lifecycle
    status; it stores fact and hands comparable records to Analytics and the
    Research Engine (doc 07 §9).
    """

    def __init__(self, ledger: ExperimentLedger, hypotheses: HypothesisRegistry) -> None:
        self._ledger = ledger
        self._hypotheses = hypotheses

    @property
    def ledger(self) -> ExperimentLedger:
        """Read access to the append-only ledger."""
        return self._ledger

    @property
    def hypotheses(self) -> HypothesisRegistry:
        return self._hypotheses

    def record_run(self, record: RunRecord) -> RunRecord:
        """Admit a run record, enforcing hypothesis gating (doc 07 §6.4).

        The record is already complete-or-rejected by its own construction; here the
        manager adds the cross-cutting gate: no run is ledgered against an
        unregistered hypothesis.
        """
        if record.hypothesis_id not in self._hypotheses:
            raise ContractViolation(
                f"run {record.run_id} references unregistered hypothesis "
                f"{record.hypothesis_id}; register the hypothesis before testing"
            )
        return self._ledger.append(record)

    def get_run(self, run_id: RunId) -> RunRecord:
        return self._ledger.get(run_id)

    def runs_for_hypothesis(self, hypothesis_id: HypothesisId) -> Sequence[RunRecord]:
        """All runs that tested a hypothesis — lineage traversal (doc 07 §9)."""
        return self._ledger.for_hypothesis(hypothesis_id)

    def compare(self, run_ids: Sequence[RunId]) -> Sequence[RunOutputs]:
        """Retrieve the substrate of several runs for common-lens comparison (doc 07 §9).

        The manager supplies comparable, reproducible substrate; **Analytics** computes
        the metric comparison (doc 11). The manager never computes a metric itself.
        """
        return tuple(self._ledger.get(run_id).outputs for run_id in run_ids)
