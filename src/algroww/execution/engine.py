"""The Execution Engine — the single, mode-agnostic order-routing path (doc 06 §4).

The Execution Engine is the one component that turns a **risk-approved target** into
the concrete orders that move current holdings toward it, and manages those orders'
lifecycle through the broker contract. It is deliberately thin and strategy-ignorant
(doc 06 §4.6): it acts on an already-approved target, never re-computing features,
signals, sizing, or risk, and never learning *why* those holdings were chosen. It
talks *only* to the :class:`~algroww.execution.broker.Broker` contract, never to a
specific broker API, so which venue is behind it is a wiring choice, not a branch
(doc 06 §4.4).

Three invariants define it (doc 06 §4.2, §6, §7; ADR-0005):

- **Diff against actual, not assumed.** Orders are the difference between the approved
  target and the broker's *reported* positions (:meth:`Broker.positions`), the source
  of truth for holdings. Driving from actual state makes execution self-correcting: a
  prior partial fill or rejection is simply re-attempted on the next diff.
- **Reconcile intended vs. actual, loudly.** Before diffing, the engine compares the
  book it last intended to hold against the broker's reported truth; a mismatch is a
  surfaced event (returned and, if a channel is wired, alerted), never a silent
  overwrite. In backtest this is trivially exact, so the same path runs in all modes.
- **Fail safe.** A tripped kill-switch halts order placement immediately — execution
  obeys the halt and "does not get a vote" (doc 06 §7), depending only on a read-only
  :class:`~algroww.foundation.monitoring.core.KillSwitchState`. A broker/technical
  failure (a :class:`~algroww.foundation.core.errors.BrokerError`) halts action and
  alerts rather than retrying blindly or assuming a fill.

The engine takes a broker-neutral target — a plain ``Mapping[Symbol, int]`` of desired
absolute share counts — and neutral ports only, so the execution ring never imports the
domain ring (preserving the acyclic domain -> execution direction the drivers rely on).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from algroww.execution.broker import Broker, Order, OrderSide
from algroww.execution.broker import Fill as Fill
from algroww.foundation.core.errors import BrokerError
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.monitoring.core import AlertChannel, KillSwitchState


@dataclass(frozen=True, slots=True)
class PositionDiscrepancy:
    """A surfaced mismatch between what Algroww intended to hold and what the broker reports.

    Reconciliation (doc 06 §6) never masks divergence: each symbol whose intended
    quantity differs from the broker's reported actual is recorded here, so a partial
    fill, rejection, or drift is a loud, analysable event rather than a silent
    overwrite. ``intended`` is the last target the engine drove toward; ``actual`` is
    the broker's authoritative position.
    """

    symbol: Symbol
    intended: int
    actual: int


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    """The honest outcome of one routing pass (doc 06 §4.5, §7).

    Records exactly what execution did: the ``submitted`` orders emitted to close the
    target-vs-actual gap, the ``discrepancies`` reconciliation surfaced, and — when the
    engine refused to act — ``halted`` with a ``halt_reason``. A halt is normal,
    recorded fail-safe control flow (a tripped kill-switch or a broker failure), not an
    exception the caller must catch.
    """

    submitted: Sequence[Order] = ()
    discrepancies: Sequence[PositionDiscrepancy] = ()
    halted: bool = False
    halt_reason: str = ""


class ExecutionEngine:
    """Routes an approved target to the broker via the target-vs-actual diff (doc 06 §4).

    Holds a :class:`~algroww.execution.broker.Broker` (the only consumer of the broker
    contract, doc 06 §5.5) and, optionally, a read-only kill-switch state to obey and an
    alert channel to surface discrepancies and halts on. It remembers the book it last
    intended to hold so it can reconcile against the broker's reported truth on the next
    pass. It is constructed by the composition root and shared by every driver: the
    Backtesting Engine routes through it in simulated time and the Live Runtime routes
    through it in wall-clock time, so the execution path is exercised identically from
    the first backtest (doc 06 §2, §4.4; ADR-0005).
    """

    def __init__(
        self,
        broker: Broker,
        *,
        kill_switch: KillSwitchState | None = None,
        alert_channel: AlertChannel | None = None,
    ) -> None:
        self._broker = broker
        self._kill_switch = kill_switch
        self._alert_channel = alert_channel
        self._intended: dict[Symbol, int] = {}

    # --- The routing pass -------------------------------------------------
    def route(self, target: Mapping[Symbol, int], as_of: datetime) -> ExecutionReport:
        """Reconcile, diff the approved target against actual holdings, and place orders.

        Returns an :class:`ExecutionReport`. The engine halts (placing no new orders)
        when the kill-switch is tripped or a broker interaction fails — fail safe, never
        a blind retry (doc 06 §7).
        """
        # Kill-switch obedience (doc 06 §7): execution stops placing orders the instant
        # the switch is tripped, independently of the upstream risk gate. It has no vote.
        if self._kill_switch is not None and self._kill_switch.is_tripped:
            reason = f"kill-switch tripped: {self._kill_switch.reason}"
            self._alert(f"execution halted: {reason}")
            return ExecutionReport(halted=True, halt_reason=reason)

        # The broker is the source of truth for actual holdings (doc 06 §6). A failure
        # to read it is a fail-safe halt: act on nothing rather than on a stale guess.
        try:
            actual = dict(self._broker.positions())
        except BrokerError as exc:
            return self._halt_on_broker_error("position query failed", exc)

        # Reconcile intended vs. actual *before* diffing, so drift is surfaced even when
        # the new target happens to mask it.
        discrepancies = self._reconcile(actual)

        # Diff the approved target against actual and emit the closing orders. A submit
        # failure halts immediately: already-placed orders stand (never assume they
        # didn't happen), no further orders are sent, and no retry is attempted.
        submitted: list[Order] = []
        for order in self._diff(target, actual):
            try:
                self._broker.submit(order, submitted_at=as_of)
            except BrokerError as exc:
                report = self._halt_on_broker_error("order submission failed", exc)
                return ExecutionReport(
                    submitted=tuple(submitted),
                    discrepancies=discrepancies,
                    halted=True,
                    halt_reason=report.halt_reason,
                )
            submitted.append(order)

        # Only a fully-routed target becomes the new intended book; a halt leaves the
        # last good intention in place for the next pass to reconcile against.
        self._intended = dict(target)
        return ExecutionReport(submitted=tuple(submitted), discrepancies=tuple(discrepancies))

    # --- Broker-contract passthroughs the drivers need --------------------
    def collect_fills(self, as_of: datetime) -> Sequence[Fill]:
        """Advance/poll the broker and return the fills known as of ``as_of``.

        In backtest the Simulated Broker simulates the feasible fills; a live adapter
        returns the venue-reported fills. The drivers thread these into their result.
        """
        return self._broker.execute_pending(as_of)

    def has_pending(self) -> bool:
        """Whether any accepted order has not yet filled (a settlement-invariant probe)."""
        return self._broker.has_pending()

    def unfilled(self) -> Sequence[Order]:
        """Orders accepted but never filled, surfaced rather than silently dropped."""
        return self._broker.unfilled()

    def positions(self) -> Mapping[Symbol, int]:
        """The broker's authoritative position book (doc 06 §6)."""
        return self._broker.positions()

    # --- Internals --------------------------------------------------------
    def _reconcile(self, actual: Mapping[Symbol, int]) -> tuple[PositionDiscrepancy, ...]:
        # A material mismatch between the last intended book and broker-reported truth
        # is surfaced, never masked (doc 06 §6). Symbols are visited in a stable order
        # so the discrepancy list is deterministic.
        discrepancies: list[PositionDiscrepancy] = []
        for symbol in sorted(set(self._intended) | set(actual), key=lambda s: s.value):
            intended = self._intended.get(symbol, 0)
            held = actual.get(symbol, 0)
            if intended != held:
                discrepancies.append(
                    PositionDiscrepancy(symbol=symbol, intended=intended, actual=held)
                )
                self._alert(
                    f"position discrepancy for {symbol.value}: "
                    f"intended {intended}, actual {held}"
                )
        return tuple(discrepancies)

    @staticmethod
    def _diff(target: Mapping[Symbol, int], actual: Mapping[Symbol, int]) -> list[Order]:
        # The target-vs-actual diff (doc 06 §4.2): iterate a sorted union of held and
        # targeted symbols so order generation is deterministic, emitting a BUY or SELL
        # for each non-zero delta. Realising a target with plain market orders is the v1
        # order type (ADR-0005); richer types are declared adapter capabilities.
        orders: list[Order] = []
        for symbol in sorted(set(target) | set(actual), key=lambda s: s.value):
            delta = target.get(symbol, 0) - actual.get(symbol, 0)
            if delta > 0:
                orders.append(Order(symbol, OrderSide.BUY, delta))
            elif delta < 0:
                orders.append(Order(symbol, OrderSide.SELL, -delta))
        return orders

    def _halt_on_broker_error(self, context: str, exc: BrokerError) -> ExecutionReport:
        reason = f"{context}: {exc}"
        self._alert(f"execution halted: {reason}")
        return ExecutionReport(halted=True, halt_reason=reason)

    def _alert(self, message: str) -> None:
        if self._alert_channel is not None:
            self._alert_channel.send(message)
