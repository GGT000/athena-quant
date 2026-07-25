"""The Risk Engine — the independent, unbypassable gate before the market (doc 05 §5).

The Portfolio Engine *proposes* an absolute target; the Risk Engine *disposes* — it
validates that target against risk policy and returns a binding APPROVE / REJECT verdict,
and it owns the kill-switch (doc 05 §5.1, §5.5). Its defining property is **independence**
(doc 05 §5.2): it depends on no strategy's or portfolio method's internals. It validates
*outputs* — a proposed :class:`~algroww.domain.portfolio.TargetPortfolio` plus observable
state as-of ``K`` — against *policy*. So a change to how strategies think or how portfolios
are built cannot weaken risk protection, because policy lives in a separate subsystem.

Two postures are structural (doc 05 §5.4, §9):

- **Rejection is normal control flow, not an error.** A rejected target is simply not
  taken (in backtest, no position; in live, no order), and the reason is recorded — a
  risk-rejection is *data* about a strategy, not a failure.
- **Fail safe, never open.** If a rule cannot be evaluated (e.g. a targeted instrument has
  no as-of price), it *rejects* rather than approving on uncertainty; and a tripped
  kill-switch rejects everything and can only be reset by a human (doc 05 §5.5).

This slice builds the gate and two reference rules (concentration and per-position value);
the rule set is a build choice (doc 05 §5.3), and each new rule is a new implementation of
the :class:`RiskRule` contract that applies at every gate automatically (doc 05 §8).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from algroww.domain.portfolio import TargetPortfolio
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import Symbol


class RiskDecision(StrEnum):
    """The binding outcome of risk validation."""

    APPROVE = "approve"
    REJECT = "reject"


@dataclass(frozen=True, slots=True)
class RiskState:
    """The observable state a rule may consult, as-of the decision instant ``K``.

    ``prices`` are the as-of prices knowable at ``K`` and are always present. The
    optional fields carry the wider context the portfolio-level rules need and are
    defaulted so a rule that only needs prices (and every call site that predates
    them) constructs a state unchanged:

    - ``capital`` — the total capital the book is sized against, needed to express
      exposure as a fraction of capital (leverage). A rule that needs it and does
      not get it fails safe rather than assuming a figure.
    - ``sectors`` — a mapping from instrument to its sector label, needed for
      per-sector concentration. A targeted instrument absent from the mapping makes
      the sector rule un-evaluable, and it fails safe.

    Keeping this a single value type means later rules (drawdown, per-strategy
    exposure) extend it with fields rather than changing every rule's signature.
    """

    prices: Mapping[Symbol, Decimal]
    capital: Decimal | None = None
    sectors: Mapping[Symbol, str] | None = None


@dataclass(frozen=True, slots=True)
class RuleResult:
    """One rule's assessment: pass, or fail with a recorded reason (doc 05 §5.3)."""

    passed: bool
    reason: str = ""

    @classmethod
    def ok(cls) -> RuleResult:
        return cls(passed=True)

    @classmethod
    def fail(cls, reason: str) -> RuleResult:
        if not reason.strip():
            raise ContractViolation("a failing RuleResult must carry a reason")
        return cls(passed=False, reason=reason)


@dataclass(frozen=True, slots=True)
class RiskVerdict:
    """The composed, binding verdict (doc 05 §5.4).

    ``reasons`` is empty on approval and holds every failing rule's reason on
    rejection, so a rejection is fully self-describing for the record.
    """

    decision: RiskDecision
    reasons: Sequence[str] = field(default_factory=tuple)

    @property
    def is_approved(self) -> bool:
        return self.decision is RiskDecision.APPROVE


class RiskRule(Protocol):
    """A single pluggable risk check (doc 05 §5.3).

    Given the proposed target and the state as-of ``K``, returns pass/fail with a
    reason. Implementations must be deterministic and must fail safe: if the check
    cannot be evaluated, return a failing result rather than passing.
    """

    def evaluate(self, target: TargetPortfolio, state: RiskState) -> RuleResult: ...


def _gross_notional(
    target: TargetPortfolio, prices: Mapping[Symbol, Decimal]
) -> tuple[dict[Symbol, Decimal], Decimal] | None:
    # Price every targeted holding; return None (un-evaluable → fail safe) if any
    # targeted instrument lacks an as-of price.
    notionals: dict[Symbol, Decimal] = {}
    for symbol, quantity in target.quantities.items():
        price = prices.get(symbol)
        if price is None:
            return None
        notionals[symbol] = price * quantity
    return notionals, sum(notionals.values(), start=Decimal(0))


class MaxWeightRule:
    """Concentration limit: no instrument may exceed a fraction of gross value (doc 05 §5.3).

    Fails safe when a targeted instrument has no as-of price (the target cannot be
    valued, so it cannot be shown safe).
    """

    def __init__(self, max_weight: Decimal) -> None:
        if not (0 < max_weight <= 1):
            raise ContractViolation("max_weight must be in (0, 1]")
        self._max_weight = max_weight

    def evaluate(self, target: TargetPortfolio, state: RiskState) -> RuleResult:
        priced = _gross_notional(target, state.prices)
        if priced is None:
            return RuleResult.fail("cannot value target: missing as-of price")
        notionals, gross = priced
        if gross <= 0:
            return RuleResult.ok()
        for symbol, notional in notionals.items():
            weight = notional / gross
            if weight > self._max_weight:
                return RuleResult.fail(
                    f"{symbol} weight {weight:.4f} exceeds cap {self._max_weight}"
                )
        return RuleResult.ok()


class MaxPositionValueRule:
    """Position-sizing limit: no single position's notional may exceed a cap (doc 05 §5.3).

    Fails safe when a targeted instrument has no as-of price.
    """

    def __init__(self, max_value: Decimal) -> None:
        if max_value <= 0:
            raise ContractViolation("max_value must be positive")
        self._max_value = max_value

    def evaluate(self, target: TargetPortfolio, state: RiskState) -> RuleResult:
        for symbol, quantity in target.quantities.items():
            price = state.prices.get(symbol)
            if price is None:
                return RuleResult.fail(f"cannot value {symbol}: missing as-of price")
            notional = price * quantity
            if notional > self._max_value:
                return RuleResult.fail(
                    f"{symbol} value {notional} exceeds cap {self._max_value}"
                )
        return RuleResult.ok()


class GrossExposureRule:
    """Leverage limit: gross notional may not exceed a fraction of capital (doc 05 §5.3).

    The portfolio-level exposure cap that matters most once many strategies net
    into one book — it bounds *total* market exposure against capital, independent
    of how any single strategy sized its slice. A fraction of ``1`` means fully
    invested with no leverage; above ``1`` permits leverage; below ``1`` forces a
    cash buffer.

    Fails safe (doc 05 §5.4) when the state carries no ``capital`` (the fraction is
    unmeasurable) or when any targeted instrument has no as-of price (the book
    cannot be valued).
    """

    def __init__(self, max_gross_fraction: Decimal) -> None:
        if max_gross_fraction <= 0:
            raise ContractViolation("max_gross_fraction must be positive")
        self._max_gross_fraction = max_gross_fraction

    def evaluate(self, target: TargetPortfolio, state: RiskState) -> RuleResult:
        if state.capital is None:
            return RuleResult.fail("cannot assess exposure: capital is unknown")
        priced = _gross_notional(target, state.prices)
        if priced is None:
            return RuleResult.fail("cannot value target: missing as-of price")
        _, gross = priced
        limit = state.capital * self._max_gross_fraction
        if gross > limit:
            return RuleResult.fail(
                f"gross exposure {gross} exceeds {self._max_gross_fraction} of "
                f"capital ({limit})"
            )
        return RuleResult.ok()


class SectorConcentrationRule:
    """Concentration limit on aggregate sector weight (doc 05 §5.3).

    Where :class:`MaxWeightRule` bounds a single instrument, this bounds a whole
    *sector*: the summed notional of every held instrument in one sector may not
    exceed a fraction of gross book value. It is the diversification guard that a
    multi-strategy book most needs, since independent strategies can unknowingly
    crowd into the same sector.

    Fails safe (doc 05 §5.4) when the state carries no ``sectors`` mapping, when a
    targeted instrument is missing from that mapping (its sector is unknown, so its
    contribution cannot be attributed), or when any targeted instrument has no
    as-of price.
    """

    def __init__(self, max_sector_weight: Decimal) -> None:
        if not (0 < max_sector_weight <= 1):
            raise ContractViolation("max_sector_weight must be in (0, 1]")
        self._max_sector_weight = max_sector_weight

    def evaluate(self, target: TargetPortfolio, state: RiskState) -> RuleResult:
        if state.sectors is None:
            return RuleResult.fail("cannot assess sector concentration: no sector map")
        priced = _gross_notional(target, state.prices)
        if priced is None:
            return RuleResult.fail("cannot value target: missing as-of price")
        notionals, gross = priced
        if gross <= 0:
            return RuleResult.ok()
        sector_notional: dict[str, Decimal] = {}
        for symbol, notional in notionals.items():
            sector = state.sectors.get(symbol)
            if sector is None:
                return RuleResult.fail(f"cannot classify {symbol}: no sector mapping")
            sector_notional[sector] = sector_notional.get(sector, Decimal(0)) + notional
        for sector, notional in sector_notional.items():
            weight = notional / gross
            if weight > self._max_sector_weight:
                return RuleResult.fail(
                    f"sector {sector} weight {weight:.4f} exceeds cap "
                    f"{self._max_sector_weight}"
                )
        return RuleResult.ok()


class KillSwitch:
    """The Risk Engine's kill-switch (doc 05 §5.5).

    Tripping is automatic (a rule or the Monitoring signal port calls :meth:`trip`);
    *reset is human-only* — no automated process, and no AI assistant, may resume
    execution, so re-entering the tripped condition cannot happen by machine. A trip
    halts *action* only; research is unaffected, and open positions are held, not
    liquidated, by default. The trip and its reason are readable for the record.
    """

    def __init__(self) -> None:
        self._tripped = False
        self._reason = ""

    @property
    def is_tripped(self) -> bool:
        return self._tripped

    @property
    def reason(self) -> str:
        return self._reason

    def trip(self, reason: str) -> None:
        if not reason.strip():
            raise ContractViolation("a kill-switch trip must carry a reason")
        # Preserve the first (root-cause) reason if already tripped.
        if not self._tripped:
            self._tripped = True
            self._reason = reason

    def reset(self) -> None:
        """Resume after a trip. Human-only: never called by any automated path."""
        self._tripped = False
        self._reason = ""


class RiskEngine:
    """Composes risk rules into a single binding verdict (doc 05 §5).

    A target is approved only if every active rule passes; any failure rejects it,
    with all failing reasons recorded. A tripped kill-switch short-circuits to
    rejection before any rule runs — it cannot be bypassed. An engine with no rules
    approves (a permissive gate is still a real gate the target must pass through).
    """

    def __init__(
        self,
        *,
        rules: Sequence[RiskRule] = (),
        kill_switch: KillSwitch | None = None,
    ) -> None:
        self._rules = tuple(rules)
        self._kill_switch = kill_switch

    @property
    def kill_switch(self) -> KillSwitch | None:
        return self._kill_switch

    def evaluate(self, target: TargetPortfolio, state: RiskState) -> RiskVerdict:
        if self._kill_switch is not None and self._kill_switch.is_tripped:
            return RiskVerdict(
                decision=RiskDecision.REJECT,
                reasons=(f"kill-switch tripped: {self._kill_switch.reason}",),
            )
        reasons = [
            result.reason
            for result in (rule.evaluate(target, state) for rule in self._rules)
            if not result.passed
        ]
        if reasons:
            return RiskVerdict(decision=RiskDecision.REJECT, reasons=tuple(reasons))
        return RiskVerdict(decision=RiskDecision.APPROVE)
