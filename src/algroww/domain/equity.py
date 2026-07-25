"""The account-value timeline primitive (doc 11 §4), shared across layers.

:class:`EquityPoint` is a single marked-to-market observation of a run's total account
value. It is *substrate* — an immutable fact a run records — not an analytic derived from
substrate, so it belongs below both the domain drivers that produce it (the backtest
engines mark positions x prices at each decision instant) and the research Analytics
subsystem that consumes it.

It lives in ``algroww.domain`` rather than ``algroww.research`` deliberately: research is
allowed to depend on domain, never the reverse. Placing the primitive here lets the
domain backtest engines emit an equity curve alongside their fills without the driver
layer importing the research layer, which would invert the dependency direction and
create a cycle. ``algroww.research.analytics`` re-exports it for backward compatibility, so
existing ``from algroww.research.analytics import EquityPoint`` call sites keep working.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from algroww.foundation.core.errors import ContractViolation

__all__ = ["EquityPoint"]


@dataclass(frozen=True, slots=True)
class EquityPoint:
    """One point on a run's account-value timeline (doc 11 §4).

    ``value`` is the total account value (cash + marked positions) at ``at``. It is
    part of the substrate a run records (doc 07); Analytics reads it, never writes
    it. Value must be non-negative and the time zone-aware — the same time
    discipline the rest of the platform enforces.
    """

    at: datetime
    value: Decimal

    def __post_init__(self) -> None:
        if self.at.tzinfo is None or self.at.tzinfo.utcoffset(self.at) is None:
            raise ContractViolation("equity point time must be timezone-aware")
        if not isinstance(self.value, Decimal):
            raise ContractViolation("equity value must be a Decimal")
        if self.value < 0:
            raise ContractViolation("equity value cannot be negative")
