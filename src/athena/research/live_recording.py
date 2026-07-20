"""Recording a live episode as a ledgered run (doc 07 §4.3, Phase 5 Slice D).

A live paper/production session produces exactly the substrate the research pipeline records ---
a marked-to-market equity timeline and a set of fills --- so doc 07 §4.3 requires it be captured
as a :class:`~athena.research.experiment.RunRecord` like any research run. Only then can Analytics
compute metrics over it and Live-vs-Expected Surveillance (doc 01 §4.19) read it back as the live
operand it compares against a validated expectation.

:class:`LiveRunRecorder` is the factory that turns a completed live session into that ledgered
record. It does two things the rest of the platform could not do until now:

- **It consumes the version accessors the wired components already expose.** The portfolio's
  ``allocation_version`` and the broker's ``cost_model_version``/``slippage_version`` --- properties
  that existed since Phase 1/3 but which *no factory read* (a tracked debt) --- are read straight
  off the wired components and folded into the run's :class:`~athena.research.experiment.
  CodeProvenance`. Detection is structural and optional: a single-strategy portfolio has no
  allocation policy to version, and a real-venue broker has no in-process cost model, so those
  keys are simply absent rather than fabricated. The caller supplies the remaining
  result-affecting versions (engine, strategy, features, risk) it alone knows.

- **It refuses to invent live-data provenance.** Live data is not a fixed snapshot, so the
  recorder cannot manufacture a :class:`~athena.research.experiment.DataProvenance`; the caller
  supplies a truthful one (the live event-time window and its ``as_of`` knowledge bound), exactly
  as it supplies the run configuration and environment. The recorder assembles only what it can
  read honestly --- the code provenance from the wired versions and the outputs from the session's
  own substrate --- and hands a complete-or-rejected record to the
  :class:`~athena.research.experiment.ExperimentManager`, which gates it on a registered hypothesis
  (doc 07 §6.4). A live episode is thus recorded exactly like research, with no dishonest inputs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol, runtime_checkable

from athena.domain.equity import EquityPoint
from athena.execution.broker import Fill
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import HypothesisId, RunId
from athena.research.experiment import (
    CodeProvenance,
    DataProvenance,
    EnvironmentFingerprint,
    ExperimentManager,
    RunConfiguration,
    RunOutputs,
    RunRecord,
)

# --- Structural views of the wired components --------------------------------


@runtime_checkable
class LiveSubstrateSource(Protocol):
    """The substrate a completed live session exposes (satisfied by ``LiveRuntime``).

    The marked-to-market equity timeline and the settled fills --- exactly the raw material
    :class:`~athena.research.experiment.RunOutputs` needs. Both live runtimes expose these as
    read-only properties, so a session can be recorded without reaching into its internals.
    """

    @property
    def equity_points(self) -> Sequence[EquityPoint]: ...

    @property
    def fills(self) -> Sequence[Fill]: ...


@runtime_checkable
class VersionedAllocation(Protocol):
    """A portfolio engine that versions its allocation policy (multi-strategy)."""

    @property
    def allocation_version(self) -> str: ...


@runtime_checkable
class VersionedExecutionCosts(Protocol):
    """A broker that versions its in-process cost and slippage models (sim/paper)."""

    @property
    def cost_model_version(self) -> str: ...

    @property
    def slippage_version(self) -> str: ...


#: Component-version keys the recorder derives from the wired components; a caller supplying one
#: is ambiguous (which value is authoritative?) and is refused.
_DERIVED_KEYS = ("allocation", "cost_model", "slippage")


class LiveRunRecorder:
    """Records a completed live session as a ledgered run record (doc 07 §4.3).

    Holds the :class:`~athena.research.experiment.ExperimentManager` (the ledger's only writer)
    and assembles a record from three sources: the session's own substrate (outputs), the version
    accessors on the wired portfolio/broker (part of the code provenance), and the truthful
    live-data/configuration/environment provenance the caller supplies. It never fabricates a data
    snapshot and never mutates anything but the ledger, through the manager's gated writer.
    """

    def __init__(self, manager: ExperimentManager) -> None:
        self._manager = manager

    def record(
        self,
        *,
        run_id: RunId,
        hypothesis_id: HypothesisId,
        source: LiveSubstrateSource,
        portfolio: object,
        broker: object,
        component_versions: Mapping[str, str],
        data: DataProvenance,
        configuration: RunConfiguration,
        environment: EnvironmentFingerprint,
        seeds: Mapping[str, int] | None = None,
        parent_id: RunId | None = None,
        supersedes: RunId | None = None,
        is_failure: bool = False,
    ) -> RunRecord:
        """Assemble and ledger the record for one completed live session.

        ``component_versions`` carries the versions only the caller knows (engine, strategy,
        features, risk); the recorder adds ``allocation``/``cost_model``/``slippage`` by reading
        the wired ``portfolio`` and ``broker`` when they expose them. Supplying a derived key is
        refused as ambiguous. The record is gated on a registered hypothesis by the manager, so a
        live run against an unknown hypothesis is rejected rather than silently ledgered.
        """
        supplied = dict(component_versions)
        for key in _DERIVED_KEYS:
            if key in supplied:
                raise ContractViolation(
                    f"component version '{key}' is derived from the wired components and "
                    "must not be supplied by the caller"
                )
        derived: dict[str, str] = {}
        if isinstance(portfolio, VersionedAllocation):
            derived["allocation"] = portfolio.allocation_version
        if isinstance(broker, VersionedExecutionCosts):
            derived["cost_model"] = broker.cost_model_version
            derived["slippage"] = broker.slippage_version

        code = CodeProvenance(component_versions={**supplied, **derived})
        outputs = RunOutputs(
            equity_points=tuple(source.equity_points),
            fills_produced=tuple(source.fills),
        )
        record = RunRecord(
            run_id=run_id,
            hypothesis_id=hypothesis_id,
            data=data,
            code=code,
            configuration=configuration,
            seeds=dict(seeds or {}),
            outputs=outputs,
            environment=environment,
            parent_id=parent_id,
            supersedes=supersedes,
            is_failure=is_failure,
        )
        return self._manager.record_run(record)
