"""Execution Engine tests (doc 06 §4, §6, §7, §10).

These pin the layer's defining invariants as failing builds: the target-vs-actual
diff, lifecycle via the contract, reconciliation that surfaces (never masks) drift,
fail-safe halting on broker failure, kill-switch obedience, and strategy-ignorance.
The engine is exercised purely through the broker contract with a controllable fake
adapter — no real broker, no strategy, no risk logic.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pytest

from algroww.domain.risk import KillSwitch
from algroww.execution.broker import BrokerCapabilities, Fill, Order, OrderSide
from algroww.execution.engine import ExecutionEngine, PositionDiscrepancy
from algroww.foundation.core.errors import BrokerUnavailable
from algroww.foundation.core.identifiers import Symbol

_A = Symbol("AAA")
_B = Symbol("BBB")
_AT = datetime(2024, 1, 2, 9, 15, tzinfo=UTC)


class _FakeBroker:
    """A controllable broker fake: scripted positions, recorded submits, optional faults."""

    def __init__(
        self,
        positions: Mapping[Symbol, int] | None = None,
        *,
        fail_submit_on: Symbol | None = None,
        fail_positions: bool = False,
    ) -> None:
        self._positions: dict[Symbol, int] = dict(positions or {})
        self.submitted: list[Order] = []
        self._fail_submit_on = fail_submit_on
        self._fail_positions = fail_positions

    @property
    def capabilities(self) -> BrokerCapabilities:
        return BrokerCapabilities()

    def submit(self, order: Order, submitted_at: datetime) -> None:
        if self._fail_submit_on is not None and order.symbol == self._fail_submit_on:
            raise BrokerUnavailable("venue timeout")
        self.submitted.append(order)

    def execute_pending(self, as_of: datetime) -> Sequence[Fill]:
        return ()

    def positions(self) -> Mapping[Symbol, int]:
        if self._fail_positions:
            raise BrokerUnavailable("cannot reach venue")
        return dict(self._positions)

    def has_pending(self) -> bool:
        return False

    def unfilled(self) -> Sequence[Order]:
        return ()


class _RecordingAlerts:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, message: str) -> None:
        self.messages.append(message)


# --- Target-to-orders diff (doc 06 §4.2) -----------------------------------
def test_diff_from_flat_buys_the_whole_target() -> None:
    broker = _FakeBroker()
    engine = ExecutionEngine(broker)
    report = engine.route({_A: 10, _B: 5}, _AT)
    assert not report.halted
    assert broker.submitted == [Order(_A, OrderSide.BUY, 10), Order(_B, OrderSide.BUY, 5)]


def test_diff_against_actual_emits_only_the_delta() -> None:
    # Working from broker-reported actual holdings (the source of truth, doc 06 §6),
    # the engine trades only the gap — self-correcting toward the target.
    broker = _FakeBroker({_A: 7})
    engine = ExecutionEngine(broker)
    report = engine.route({_A: 10, _B: 5}, _AT)
    assert broker.submitted == [Order(_A, OrderSide.BUY, 3), Order(_B, OrderSide.BUY, 5)]
    assert report.submitted == tuple(broker.submitted)


def test_diff_sells_down_an_overweight_holding() -> None:
    broker = _FakeBroker({_A: 12})
    engine = ExecutionEngine(broker)
    engine.route({_A: 4}, _AT)
    assert broker.submitted == [Order(_A, OrderSide.SELL, 8)]


def test_target_equal_to_actual_emits_no_orders() -> None:
    broker = _FakeBroker({_A: 10})
    engine = ExecutionEngine(broker)
    report = engine.route({_A: 10}, _AT)
    assert broker.submitted == []
    assert report.submitted == ()


def test_order_generation_is_deterministic_by_symbol() -> None:
    # Two identical routes over the same target+actual produce the identical order
    # sequence, sorted by symbol value (doc 06 §10 determinism).
    def _run() -> list[Order]:
        broker = _FakeBroker({_B: 1})
        ExecutionEngine(broker).route({_A: 2, _B: 3}, _AT)
        return broker.submitted

    assert _run() == _run()
    assert _run() == [Order(_A, OrderSide.BUY, 2), Order(_B, OrderSide.BUY, 2)]


# --- Reconciliation: intended vs. actual (doc 06 §6) -----------------------
def test_reconciliation_is_silent_when_actual_matches_intended() -> None:
    broker = _FakeBroker()
    engine = ExecutionEngine(broker)
    engine.route({_A: 10}, _AT)  # intended is now {A: 10}
    broker._positions = {_A: 10}  # a full fill: actual matches intended
    report = engine.route({_A: 10}, _AT)
    assert report.discrepancies == ()


def test_reconciliation_surfaces_a_partial_fill_and_self_corrects() -> None:
    alerts = _RecordingAlerts()
    broker = _FakeBroker()
    engine = ExecutionEngine(broker, alert_channel=alerts)
    engine.route({_A: 10}, _AT)  # intended {A: 10}; broker still reports flat
    broker.submitted.clear()
    broker._positions = {_A: 6}  # only 6 of 10 actually filled
    report = engine.route({_A: 10}, _AT)
    # The drift is surfaced (returned and alerted), never masked...
    assert report.discrepancies == (PositionDiscrepancy(symbol=_A, intended=10, actual=6),)
    assert any("discrepancy" in message for message in alerts.messages)
    # ...and execution self-corrects toward the target from actual state.
    assert broker.submitted == [Order(_A, OrderSide.BUY, 4)]


# --- Fail-safe (doc 06 §7) -------------------------------------------------
def test_broker_submit_failure_halts_without_retry() -> None:
    alerts = _RecordingAlerts()
    broker = _FakeBroker(fail_submit_on=_B)
    engine = ExecutionEngine(broker, alert_channel=alerts)
    report = engine.route({_A: 3, _B: 4}, _AT)
    # The A order placed; the B submit failed, so the engine halts — it does not retry
    # and does not proceed to any further order.
    assert report.halted
    assert broker.submitted == [Order(_A, OrderSide.BUY, 3)]
    assert report.submitted == (Order(_A, OrderSide.BUY, 3),)
    assert any("halted" in message for message in alerts.messages)


def test_position_query_failure_halts_before_any_order() -> None:
    broker = _FakeBroker(fail_positions=True)
    engine = ExecutionEngine(broker)
    report = engine.route({_A: 3}, _AT)
    assert report.halted
    assert broker.submitted == []


# --- Kill-switch obedience (doc 06 §7; doc 05 §5.5) ------------------------
def test_tripped_kill_switch_places_no_orders() -> None:
    # The real Risk-Engine kill-switch satisfies the read-only state port structurally,
    # and a trip halts order placement immediately — execution obeys, without a vote.
    alerts = _RecordingAlerts()
    switch = KillSwitch()
    switch.trip("daily loss limit breached")
    broker = _FakeBroker()
    engine = ExecutionEngine(broker, kill_switch=switch, alert_channel=alerts)
    report = engine.route({_A: 10}, _AT)
    assert report.halted
    assert "daily loss limit breached" in report.halt_reason
    assert broker.submitted == []
    assert any("kill-switch" in message for message in alerts.messages)


def test_untripped_kill_switch_permits_routing() -> None:
    broker = _FakeBroker()
    engine = ExecutionEngine(broker, kill_switch=KillSwitch())
    report = engine.route({_A: 10}, _AT)
    assert not report.halted
    assert broker.submitted == [Order(_A, OrderSide.BUY, 10)]


# --- Strategy-ignorance (doc 06 §4.6, §10) ---------------------------------
def test_engine_routes_from_a_plain_target_with_no_strategy_knowledge() -> None:
    # The engine's routing surface accepts only a broker-neutral target mapping and a
    # time — never a strategy, observation, signal, or risk object. It cannot know why
    # the holdings were chosen.
    params = list(inspect.signature(ExecutionEngine.route).parameters)
    assert params == ["self", "target", "as_of"]


@pytest.mark.parametrize("bad_forbidden", ["strategy", "observation", "signal", "risk"])
def test_engine_has_no_upstream_concepts(bad_forbidden: str) -> None:
    assert not hasattr(ExecutionEngine, bad_forbidden)
