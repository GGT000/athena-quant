"""The Analytics subsystem (doc 11): versioned metrics over immutable run substrate.

Analytics turns the raw *substrate* a run records — its equity/cash timeline and its
fills — into performance, risk, cost, and tax-aware *metrics*, and does so under three
non-negotiable disciplines drawn from doc 11:

- **Read-only over immutable fact (doc 11 §1, §7).** Analytics consumes a
  :class:`RunSubstrate` view and never writes back. It is an insight layer, not a second
  source of truth; if it ever disagreed with the ledger, the ledger wins.
- **Every metric is versioned (doc 11 §5).** A metric has a canonical
  :class:`MetricId` (name + version), and every :class:`MetricValue` records the id that
  produced it. This is why metrics can evolve while historical substrate stays immutable:
  a past run is re-analyzable under a new metric version without being re-executed. It is
  also why comparison is version-aware — :func:`compare` refuses to compare values produced
  by different metric definitions.
- **Insufficient substrate is surfaced, never guessed (doc 11 §7).** When a metric needs
  substrate a run did not provide (too few equity points, zero starting capital), it yields
  :meth:`MetricValue.unavailable` with a reason rather than fabricating a number.

Analytics *informs* the Research Engine and Live-vs-Expected Surveillance (doc 11 §2); it
never makes a promotion, trading, or risk decision, and its failure degrades insight, never
correctness or safety (doc 11 §7). The tax-aware and holding-duration-aware total-return
metrics promised by docs 02/03 are owned and redeemed here (doc 11 §4), consuming recorded
fill/charge inputs — never fabricated tax facts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from athena.execution.broker import Fill, OrderSide
from athena.execution.costs import Segment, TaxTreatment, classify_gain
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import Symbol

# --- Run substrate (the read-only input) -------------------------------------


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


@runtime_checkable
class RunSubstrate(Protocol):
    """The read-only view of a run's recorded substrate (doc 11 §1, §3).

    Deliberately read-only: it exposes the equity timeline and the fills, and offers
    no mutation. The Experiment Ledger (doc 07) produces conforming substrate; the
    :class:`InMemorySubstrate` reference serves tests and in-process backtests. If a
    run did not record something a metric needs, the metric surfaces the gap — the
    substrate never fabricates it.
    """

    def equity_curve(self) -> Sequence[EquityPoint]: ...

    def fills(self) -> Sequence[Fill]: ...


class InMemorySubstrate:
    """A fixture-backed :class:`RunSubstrate` reference (read-only by construction).

    Holds an immutable copy of an equity timeline (sorted by time) and fills. It has
    no write API at all — Analytics physically cannot mutate a run through it.
    """

    def __init__(self, equity_curve: Sequence[EquityPoint], fills: Sequence[Fill]) -> None:
        self._equity_curve = tuple(sorted(equity_curve, key=lambda point: point.at))
        self._fills = tuple(fills)

    def equity_curve(self) -> Sequence[EquityPoint]:
        return self._equity_curve

    def fills(self) -> Sequence[Fill]:
        return self._fills


# --- Metric identity and value -----------------------------------------------


@dataclass(frozen=True, slots=True)
class MetricId:
    """The canonical identity of a metric definition: a name and a version (doc 11 §5).

    Two metrics that compute a quantity differently must carry different versions
    (or different names); the registry enforces one identity to one definition, so a
    named metric means exactly one computation — the basis of honest comparison.
    """

    name: str
    version: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ContractViolation("metric name cannot be blank")
        if not self.version.strip():
            raise ContractViolation("metric version cannot be blank")

    def __str__(self) -> str:
        return f"{self.name}@{self.version}"


@dataclass(frozen=True, slots=True)
class MetricValue:
    """A computed metric, tagged with the :class:`MetricId` that produced it (doc 11 §5).

    ``magnitude`` is the value; when it is ``None`` the metric was *unavailable* and
    ``unavailable_reason`` explains why (missing/insufficient substrate, doc 11 §7).
    Carrying the producing id on every value is what makes comparison version-aware
    and reports reproducible.
    """

    metric_id: MetricId
    magnitude: Decimal | None = None
    unavailable_reason: str | None = None

    @classmethod
    def of(cls, metric_id: MetricId, magnitude: Decimal) -> MetricValue:
        return cls(metric_id=metric_id, magnitude=magnitude)

    @classmethod
    def unavailable(cls, metric_id: MetricId, reason: str) -> MetricValue:
        """The explicit "substrate insufficient" state — surfaced, never guessed."""
        return cls(metric_id=metric_id, magnitude=None, unavailable_reason=reason)

    @property
    def is_available(self) -> bool:
        return self.magnitude is not None

    def require(self) -> Decimal:
        """Return the magnitude, or fail loudly if the metric was unavailable."""
        if self.magnitude is None:
            raise ContractViolation(
                f"metric {self.metric_id} is unavailable: {self.unavailable_reason}"
            )
        return self.magnitude


@runtime_checkable
class Metric(Protocol):
    """A pluggable, versioned computation over run substrate (doc 11 §4, §5).

    ``metric_id`` is its canonical identity; ``compute`` reads the substrate and
    returns a :class:`MetricValue` tagged with that id — available or explicitly
    unavailable, never a fabricated fallback.
    """

    @property
    def metric_id(self) -> MetricId: ...

    def compute(self, substrate: RunSubstrate) -> MetricValue: ...


class MetricRegistry:
    """A catalog mapping each :class:`MetricId` to exactly one definition (doc 11 §5).

    One identity, one computation: registering a different metric under an existing
    id is refused; re-registering the same object is idempotent. This defeats the
    "two subtly different definitions of the same metric" problem that would make
    cross-experiment comparison dishonest.
    """

    def __init__(self) -> None:
        self._metrics: dict[MetricId, Metric] = {}

    def register(self, metric: Metric) -> None:
        existing = self._metrics.get(metric.metric_id)
        if existing is not None and existing is not metric:
            raise ContractViolation(
                f"metric id {metric.metric_id} is already registered to a different definition"
            )
        self._metrics[metric.metric_id] = metric

    def get(self, metric_id: MetricId) -> Metric:
        metric = self._metrics.get(metric_id)
        if metric is None:
            raise ContractViolation(f"no metric registered under {metric_id}")
        return metric

    def __contains__(self, metric_id: MetricId) -> bool:
        return metric_id in self._metrics

    def ids(self) -> Sequence[MetricId]:
        return tuple(self._metrics)


@dataclass(frozen=True, slots=True)
class MetricReport:
    """A reproducible bundle of computed metrics over one run's substrate (doc 11 §5).

    Keyed by :class:`MetricId`, so the report *names its metric versions*: given the
    same substrate and the same metric ids, the report regenerates identically
    (doc 11 §5, §8). It records values as-computed — including unavailable ones — so a
    gap is visible rather than silently dropped.
    """

    values: Mapping[MetricId, MetricValue]

    def get(self, metric_id: MetricId) -> MetricValue:
        value = self.values.get(metric_id)
        if value is None:
            raise ContractViolation(f"metric {metric_id} is not in this report")
        return value

    def metric_versions(self) -> Mapping[str, str]:
        """The name→version map the report was computed under (for provenance)."""
        return {metric_id.name: metric_id.version for metric_id in self.values}


def compare(left: MetricValue, right: MetricValue) -> Decimal:
    """Difference ``left - right`` of two metric values, refusing dishonest comparisons.

    Comparison is version-aware (doc 11 §5, §7): comparing values produced by
    different metric definitions is refused, as is comparing an unavailable value —
    Analytics never silently compares numbers computed different ways or fabricates a
    missing operand.
    """
    if left.metric_id != right.metric_id:
        raise ContractViolation(
            f"cannot compare metrics of different definitions: "
            f"{left.metric_id} vs {right.metric_id}"
        )
    return left.require() - right.require()


class AnalyticsEngine:
    """Computes registered metrics over run substrate (doc 11 §4-§6).

    Holds a :class:`MetricRegistry` and evaluates metrics read-only over a
    :class:`RunSubstrate`. It makes no decision and mutates nothing; it only turns
    substrate into tagged, versioned :class:`MetricValue`\\ s and reports.
    """

    def __init__(self, registry: MetricRegistry) -> None:
        self._registry = registry

    @property
    def registry(self) -> MetricRegistry:
        return self._registry

    def compute(self, metric_id: MetricId, substrate: RunSubstrate) -> MetricValue:
        return self._registry.get(metric_id).compute(substrate)

    def report(
        self, metric_ids: Sequence[MetricId], substrate: RunSubstrate
    ) -> MetricReport:
        """Compute a set of metrics into a reproducible, version-naming report."""
        return MetricReport(
            values={metric_id: self.compute(metric_id, substrate) for metric_id in metric_ids}
        )


# --- Shared helpers ----------------------------------------------------------


def _period_returns(curve: Sequence[EquityPoint]) -> list[Decimal] | None:
    """Simple period returns from an equity curve, or ``None`` if not computable."""
    if len(curve) < 2:
        return None
    returns: list[Decimal] = []
    for previous, current in zip(curve, curve[1:], strict=False):
        if previous.value <= 0:
            return None
        returns.append(current.value / previous.value - Decimal(1))
    return returns


def _sample_stdev(values: Sequence[Decimal]) -> Decimal | None:
    """Sample standard deviation, or ``None`` if fewer than two observations."""
    if len(values) < 2:
        return None
    mean = sum(values, start=Decimal(0)) / len(values)
    variance = sum(((v - mean) ** 2 for v in values), start=Decimal(0)) / (len(values) - 1)
    return variance.sqrt()


# --- Reference performance metrics -------------------------------------------


@dataclass(frozen=True, slots=True)
class TotalReturn:
    """Total account return over the run: ``final / initial - 1`` (doc 11 §4).

    Because the equity curve is the realized account value, this is net of costs
    already reflected in that value. Unavailable if there are fewer than two points
    or the initial value is non-positive.
    """

    version: str = "1.0"

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name="total_return", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        curve = substrate.equity_curve()
        if len(curve) < 2:
            return MetricValue.unavailable(self.metric_id, "need at least two equity points")
        initial, final = curve[0].value, curve[-1].value
        if initial <= 0:
            return MetricValue.unavailable(self.metric_id, "initial equity must be positive")
        return MetricValue.of(self.metric_id, final / initial - Decimal(1))


@dataclass(frozen=True, slots=True)
class MaxDrawdown:
    """The largest peak-to-trough decline over the equity curve (doc 11 §4).

    Reported as a non-negative fraction (``0.2`` = a 20% drawdown). Unavailable on an
    empty curve or if a running peak is non-positive.
    """

    version: str = "1.0"

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name="max_drawdown", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        curve = substrate.equity_curve()
        if not curve:
            return MetricValue.unavailable(self.metric_id, "empty equity curve")
        peak = curve[0].value
        worst = Decimal(0)
        for point in curve:
            if point.value > peak:
                peak = point.value
            if peak <= 0:
                return MetricValue.unavailable(self.metric_id, "non-positive running peak")
            drawdown = (peak - point.value) / peak
            worst = max(worst, drawdown)
        return MetricValue.of(self.metric_id, worst)


@dataclass(frozen=True, slots=True)
class AnnualizedVolatility:
    """Annualized sample volatility of period returns (doc 11 §4).

    ``periods_per_year`` is part of the definition (daily bars → 252), so it is baked
    into the identity: two volatilities with different annualization are different
    metrics. Unavailable with fewer than two period returns.
    """

    periods_per_year: int
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.periods_per_year <= 0:
            raise ContractViolation("periods_per_year must be positive")

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name=f"volatility.annualized.{self.periods_per_year}", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        returns = _period_returns(substrate.equity_curve())
        if returns is None:
            return MetricValue.unavailable(self.metric_id, "non-positive or too-few equity points")
        stdev = _sample_stdev(returns)
        if stdev is None:
            return MetricValue.unavailable(self.metric_id, "need at least two period returns")
        return MetricValue.of(self.metric_id, stdev * Decimal(self.periods_per_year).sqrt())


@dataclass(frozen=True, slots=True)
class SharpeRatio:
    """Annualized Sharpe-style ratio of excess period returns (doc 11 §4).

    ``periods_per_year`` and ``risk_free_rate`` (a per-period rate) are definitional,
    so both are encoded in the identity. Unavailable when volatility is zero or there
    are too few returns — never divides by zero silently.
    """

    periods_per_year: int
    risk_free_rate: Decimal = Decimal(0)
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.periods_per_year <= 0:
            raise ContractViolation("periods_per_year must be positive")

    @property
    def metric_id(self) -> MetricId:
        return MetricId(
            name=f"sharpe.annualized.{self.periods_per_year}.rf{self.risk_free_rate}",
            version=self.version,
        )

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        returns = _period_returns(substrate.equity_curve())
        if returns is None:
            return MetricValue.unavailable(self.metric_id, "non-positive or too-few equity points")
        excess = [r - self.risk_free_rate for r in returns]
        stdev = _sample_stdev(excess)
        if stdev is None:
            return MetricValue.unavailable(self.metric_id, "need at least two period returns")
        if stdev == 0:
            return MetricValue.unavailable(self.metric_id, "zero volatility; Sharpe undefined")
        mean = sum(excess, start=Decimal(0)) / len(excess)
        return MetricValue.of(self.metric_id, mean / stdev * Decimal(self.periods_per_year).sqrt())


# --- Reference cost & turnover metrics ---------------------------------------


@dataclass(frozen=True, slots=True)
class TotalCharges:
    """The sum of all statutory/brokerage charges across fills (doc 11 §4).

    Answers "how much did costs eat?" — the honesty question docs 03/08 depend on.
    Always available (zero when there were no fills).
    """

    version: str = "1.0"

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name="total_charges", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        total = sum((fill.charges.total for fill in substrate.fills()), start=Decimal(0))
        return MetricValue.of(self.metric_id, total)


@dataclass(frozen=True, slots=True)
class CostDrag:
    """Total charges as a fraction of starting capital (doc 11 §4).

    Expresses cost as a return headwind. Unavailable if starting capital is
    non-positive or the curve is empty.
    """

    version: str = "1.0"

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name="cost_drag", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        curve = substrate.equity_curve()
        if not curve:
            return MetricValue.unavailable(self.metric_id, "empty equity curve")
        initial = curve[0].value
        if initial <= 0:
            return MetricValue.unavailable(self.metric_id, "initial equity must be positive")
        total = sum((fill.charges.total for fill in substrate.fills()), start=Decimal(0))
        return MetricValue.of(self.metric_id, total / initial)


@dataclass(frozen=True, slots=True)
class Turnover:
    """Total traded notional across all fills (doc 11 §4).

    The absolute value traded, summed over fills — a raw activity measure used by
    attribution and cost analysis. Always available.
    """

    version: str = "1.0"

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name="turnover", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        traded = sum(
            (fill.price * Decimal(fill.quantity) for fill in substrate.fills()),
            start=Decimal(0),
        )
        return MetricValue.of(self.metric_id, traded)


# --- Tax-aware & holding-duration-aware metrics (doc 11 §4) -------------------


@dataclass(frozen=True, slots=True)
class RealizedLot:
    """One closed round-trip: a matched buy quantity later sold (doc 11 §4).

    Carries the holding duration and gross P&L needed to classify and tax the gain
    (doc 03 §8). ``holding_days`` drives LTCG/STCG classification for delivery
    trades; ``gross_pnl`` is pre-tax, pre-charge realized profit.
    """

    symbol: Symbol
    quantity: int
    buy_price: Decimal
    sell_price: Decimal
    holding_days: int
    gross_pnl: Decimal


@dataclass(slots=True)
class _OpenLot:
    """A mutable, still-open buy lot awaiting a matching sell (FIFO bookkeeping)."""

    quantity: int
    price: Decimal
    at: datetime


def realized_lots(fills: Sequence[Fill]) -> list[RealizedLot]:
    """Match buys to sells FIFO per symbol into closed round-trip lots (doc 11 §4).

    Long round-trips only in v1 (buy then sell): selling more than has been bought is
    a contract violation, not a silent short. Open positions (unsold buys) simply
    contribute no realized lot. Holding duration is the whole-day gap between the
    matched buy and sell fill times.
    """
    open_buys: dict[Symbol, list[_OpenLot]] = {}
    lots: list[RealizedLot] = []
    for fill in sorted(fills, key=lambda f: f.fill_time):
        queue = open_buys.setdefault(fill.symbol, [])
        if fill.side is OrderSide.BUY:
            queue.append(_OpenLot(quantity=fill.quantity, price=fill.price, at=fill.fill_time))
            continue
        remaining = fill.quantity
        while remaining > 0:
            if not queue:
                raise ContractViolation(
                    f"sell of {fill.symbol} exceeds bought quantity; shorting unsupported in v1"
                )
            lot = queue[0]
            matched = min(lot.quantity, remaining)
            lots.append(
                RealizedLot(
                    symbol=fill.symbol,
                    quantity=matched,
                    buy_price=lot.price,
                    sell_price=fill.price,
                    holding_days=(fill.fill_time - lot.at).days,
                    gross_pnl=(fill.price - lot.price) * Decimal(matched),
                )
            )
            remaining -= matched
            if matched == lot.quantity:
                queue.pop(0)
            else:
                lot.quantity -= matched
    return lots


@runtime_checkable
class TaxModel(Protocol):
    """The tax owed on a realized gain, given its treatment (doc 11 §5, §9).

    The concrete tax rates are a build-phase choice (doc 11 §9 open #2), so the model
    is injected. Analytics owns the *metric* (pre/post-tax return); the model owns the
    *rates*. Losses (non-positive gains) must incur no tax.
    """

    def tax_for(self, treatment: TaxTreatment, gain: Decimal) -> Decimal: ...


@dataclass(frozen=True, slots=True)
class FlatRateTaxModel:
    """A flat-rate reference :class:`TaxModel` keyed by treatment (doc 11 §9).

    Applies a fixed rate to each positive realized gain by its LTCG/STCG/intraday
    classification; losses incur no tax. Rates are illustrative defaults, not tax
    advice — the real schedule is a build-phase decision.
    """

    ltcg_rate: Decimal = Decimal("0.125")
    stcg_rate: Decimal = Decimal("0.20")
    intraday_rate: Decimal = Decimal("0.30")

    def tax_for(self, treatment: TaxTreatment, gain: Decimal) -> Decimal:
        if gain <= 0:
            return Decimal(0)
        rate = {
            TaxTreatment.LTCG: self.ltcg_rate,
            TaxTreatment.STCG: self.stcg_rate,
            TaxTreatment.INTRADAY: self.intraday_rate,
        }[treatment]
        return gain * rate


@dataclass(frozen=True, slots=True)
class PreTaxRealizedReturn:
    """Realized round-trip P&L as a fraction of starting capital (doc 11 §4).

    Sums gross realized P&L over closed lots and expresses it against initial equity.
    Unavailable if starting capital is non-positive or the curve is empty.
    """

    version: str = "1.0"

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name="realized_return.pretax", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        curve = substrate.equity_curve()
        if not curve:
            return MetricValue.unavailable(self.metric_id, "empty equity curve")
        initial = curve[0].value
        if initial <= 0:
            return MetricValue.unavailable(self.metric_id, "initial equity must be positive")
        pnl = sum((lot.gross_pnl for lot in realized_lots(substrate.fills())), start=Decimal(0))
        return MetricValue.of(self.metric_id, pnl / initial)


@dataclass(frozen=True, slots=True)
class PostTaxRealizedReturn:
    """Post-tax realized round-trip return, tax-aware and holding-duration-aware.

    Redeems the promissory note of docs 02 §5.4 / 03 §8 (doc 11 §4): each closed lot's
    gain is classified by segment and holding duration (:func:`classify_gain`), taxed
    by the injected :class:`TaxModel`, and the net summed against starting capital.
    ``segment`` is a definitional input (v1 fills are delivery), so it is encoded in
    the identity. Unavailable if starting capital is non-positive or the curve empty.
    """

    tax_model: TaxModel
    segment: Segment = Segment.DELIVERY
    version: str = "1.0"

    @property
    def metric_id(self) -> MetricId:
        return MetricId(name=f"realized_return.posttax.{self.segment}", version=self.version)

    def compute(self, substrate: RunSubstrate) -> MetricValue:
        curve = substrate.equity_curve()
        if not curve:
            return MetricValue.unavailable(self.metric_id, "empty equity curve")
        initial = curve[0].value
        if initial <= 0:
            return MetricValue.unavailable(self.metric_id, "initial equity must be positive")
        net = Decimal(0)
        for lot in realized_lots(substrate.fills()):
            treatment = classify_gain(self.segment, lot.holding_days)
            tax = self.tax_model.tax_for(treatment, lot.gross_pnl)
            net += lot.gross_pnl - tax
        return MetricValue.of(self.metric_id, net / initial)
