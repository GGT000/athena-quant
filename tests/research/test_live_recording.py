"""Live-run recorder tests (doc 07 §4.3, Phase 5 Slice D).

The recorder turns a completed live session into a ledgered run record. Under test: it consumes
the wired components' version accessors into the code provenance (closing the tracked Phase-1/3
debt), it omits versions that do not exist rather than fabricating them, it refuses caller-supplied
derived keys as ambiguous, it carries the session's own substrate into the outputs, and it is gated
on a registered hypothesis by the manager.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from algroww.domain.equity import EquityPoint
from algroww.execution.broker import Fill, OrderSide
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import HypothesisId, RunId, Symbol
from algroww.research.experiment import (
    DataProvenance,
    EnvironmentFingerprint,
    ExperimentLedger,
    ExperimentManager,
    HypothesisOrigin,
    HypothesisRecord,
    HypothesisRegistry,
    RunConfiguration,
    RunRecord,
)
from algroww.research.live_recording import LiveRunRecorder

_HYP = HypothesisId("h1")
_RUN = RunId("live/2024-06-01")
_SYM = Symbol("INFY")
_EPOCH = datetime(2024, 6, 1, 15, 30, tzinfo=UTC)


class _FakeSource:
    """A completed live session's substrate (the shape LiveRuntime exposes)."""

    def __init__(self, equity: Sequence[EquityPoint], fills: Sequence[Fill]) -> None:
        self._equity = tuple(equity)
        self._fills = tuple(fills)

    @property
    def equity_points(self) -> Sequence[EquityPoint]:
        return self._equity

    @property
    def fills(self) -> Sequence[Fill]:
        return self._fills


class _MultiPortfolio:
    """A portfolio that versions its allocation policy (multi-strategy shape)."""

    @property
    def allocation_version(self) -> str:
        return "equal-weight@2.1"


class _SinglePortfolio:
    """A single-strategy portfolio: no allocation policy to version."""

    @property
    def capital(self) -> Decimal:
        return Decimal(1_000_000)


class _SimBroker:
    """A sim/paper broker that versions its in-process cost and slippage models."""

    @property
    def cost_model_version(self) -> str:
        return "nse-delivery@1.3"

    @property
    def slippage_version(self) -> str:
        return "fixed-bps@1.0"


class _VenueBroker:
    """A real-venue broker: no in-process cost/slippage model to version."""


def _point(day: int, value: str) -> EquityPoint:
    return EquityPoint(at=_EPOCH + timedelta(days=day), value=Decimal(value))


def _fill() -> Fill:
    return Fill(
        symbol=_SYM,
        side=OrderSide.BUY,
        quantity=1,
        price=Decimal(100),
        fill_time=_EPOCH,
    )


def _data() -> DataProvenance:
    # Truthful live-data provenance: the caller supplies the live window and knowledge bound.
    return DataProvenance(
        snapshot_id="live/nse/2024-06-01",
        event_time_start=_EPOCH,
        event_time_end=_EPOCH + timedelta(days=1),
        as_of=_EPOCH + timedelta(days=1),
    )


def _manager(*, register: bool = True) -> ExperimentManager:
    registry = HypothesisRegistry()
    if register:
        registry.register(
            HypothesisRecord(
                hypothesis_id=_HYP,
                statement="momentum persists in Nifty midcaps",
                origin=HypothesisOrigin.RESEARCHER,
            )
        )
    return ExperimentManager(ExperimentLedger(), registry)


def _record(
    recorder: LiveRunRecorder,
    *,
    portfolio: object,
    broker: object,
    component_versions: dict[str, str] | None = None,
) -> RunRecord:
    source = _FakeSource(
        equity=(_point(0, "1000000"), _point(1, "1010000")),
        fills=(_fill(),),
    )
    return recorder.record(
        run_id=_RUN,
        hypothesis_id=_HYP,
        source=source,
        portfolio=portfolio,
        broker=broker,
        component_versions=component_versions
        or {"engine": "1.0", "strategy": "momentum@1.2", "risk": "1.0"},
        data=_data(),
        configuration=RunConfiguration(universe=(_SYM,)),
        environment=EnvironmentFingerprint(dependencies={}, platform="test"),
    )


# --- Consuming the version accessors (closing the tracked debt) ---------------


def test_records_consuming_allocation_cost_and_slippage_versions() -> None:
    manager = _manager()
    record = _record(
        LiveRunRecorder(manager), portfolio=_MultiPortfolio(), broker=_SimBroker()
    )
    versions = record.code.component_versions
    # Derived from the wired components -- the three properties no factory read until now.
    assert versions["allocation"] == "equal-weight@2.1"
    assert versions["cost_model"] == "nse-delivery@1.3"
    assert versions["slippage"] == "fixed-bps@1.0"
    # Merged with the caller-supplied result-affecting versions.
    assert versions["engine"] == "1.0"
    assert versions["strategy"] == "momentum@1.2"
    # And the record is in the ledger.
    assert _RUN in manager.ledger


def test_a_single_strategy_portfolio_contributes_no_allocation_version() -> None:
    record = _record(
        LiveRunRecorder(_manager()), portfolio=_SinglePortfolio(), broker=_SimBroker()
    )
    # No allocation policy exists to version -> the key is absent, not fabricated.
    assert "allocation" not in record.code.component_versions
    assert record.code.component_versions["cost_model"] == "nse-delivery@1.3"


def test_a_venue_broker_contributes_no_cost_or_slippage_version() -> None:
    record = _record(
        LiveRunRecorder(_manager()), portfolio=_MultiPortfolio(), broker=_VenueBroker()
    )
    versions = record.code.component_versions
    assert "cost_model" not in versions
    assert "slippage" not in versions
    assert versions["allocation"] == "equal-weight@2.1"


# --- Honesty guards -----------------------------------------------------------


def test_a_caller_cannot_supply_a_derived_version_key() -> None:
    with pytest.raises(ContractViolation):
        _record(
            LiveRunRecorder(_manager()),
            portfolio=_MultiPortfolio(),
            broker=_SimBroker(),
            component_versions={"engine": "1.0", "allocation": "hand-supplied"},
        )


def test_the_live_substrate_flows_into_the_run_outputs() -> None:
    record = _record(
        LiveRunRecorder(_manager()), portfolio=_MultiPortfolio(), broker=_SimBroker()
    )
    assert len(record.outputs.equity_curve()) == 2
    assert len(record.outputs.fills()) == 1


def test_recording_against_an_unregistered_hypothesis_is_refused() -> None:
    with pytest.raises(ContractViolation):
        _record(
            LiveRunRecorder(_manager(register=False)),
            portfolio=_MultiPortfolio(),
            broker=_SimBroker(),
        )
