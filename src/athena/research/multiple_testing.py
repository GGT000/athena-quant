"""Multiple-testing accounting (doc 08 §6): judge significance relative to search breadth.

This is one of the most important and most neglected honesty mechanisms in quantitative
research, and the Research Engine owns it. If a researcher tests five hundred variants of an
idea and reports the best one, that best-of-500 *looks* profitable purely because of the
breadth of the search — an inflated significance produced by searching, not by edge. Reporting
it as a single tested hypothesis is a lie the platform must make structurally hard to tell.

The defense, per doc 08 §6.2, is that **every hypothesis and every run is registered**
(doc 07), so the platform has the one thing needed to defeat this: a complete record of *how
much was tried*. This module reads that record — hypothesis lineage from the registry, run
counts from the ledger — to measure a hypothesis family's search breadth, and applies a
pluggable adjustment that **raises the bar a result must clear as the breadth grows**.

Division of labor (doc 08 §6.3): the Experiment Manager supplies the count and lineage; the
Research Engine applies the adjusted bar. The *specific statistical method* is a build-phase
choice (doc 08 §12 open item 2); the *architectural requirement* — that the search history is
tracked and significance is judged relative to it, never in isolation — is fixed here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, runtime_checkable

from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import HypothesisId
from athena.research.experiment import ExperimentLedger, HypothesisRegistry

# --- Search breadth (measured from the registered record) ---------------------


@dataclass(frozen=True, slots=True)
class SearchBreadth:
    """How much was tried around a hypothesis family (doc 08 §6.2).

    A *family* is a root hypothesis and every hypothesis derived from it (doc 07 lineage).
    ``runs_tried`` is the count of every run recorded across the family — the number of
    tested configurations, which is the ``N`` that inflates a best-of-N result.
    ``hypotheses_tried`` counts the family members that were actually tested (had at least
    one run); ``hypotheses_registered`` counts all family members, tested or not.
    """

    family_root: HypothesisId
    hypotheses_registered: int
    hypotheses_tried: int
    runs_tried: int

    def __post_init__(self) -> None:
        if self.hypotheses_registered < 1:
            raise ContractViolation("a family always contains at least its root")
        if self.hypotheses_tried < 0 or self.runs_tried < 0:
            raise ContractViolation("search counts cannot be negative")
        if self.hypotheses_tried > self.hypotheses_registered:
            raise ContractViolation("tried hypotheses cannot exceed registered hypotheses")

    @property
    def trials(self) -> int:
        """The effective number of tests for significance adjustment (>= 1).

        Every recorded run is a test; a family with no runs yet still counts as one
        trial so a first, untested result is judged as a single hypothesis, never as
        zero tests.
        """

        return max(self.runs_tried, 1)


# --- The pluggable adjustment (the "how" is a build choice) -------------------


@runtime_checkable
class MultipleTestingAdjustment(Protocol):
    """Raises a single-hypothesis pass bar to account for search breadth (doc 08 §6.2).

    ``adjust`` takes the bar a *single* hypothesis would need to clear (for a
    higher-is-better score) and the number of trials, and returns a bar that is
    non-decreasing in ``trials`` and never below ``base_bar``. It is *versioned* — like
    every metric and model on the platform — so a recorded advancement decision can name
    the exact adjustment that produced its bar.
    """

    @property
    def version(self) -> str: ...

    def adjust(self, base_bar: Decimal, trials: int) -> Decimal: ...


@dataclass(frozen=True, slots=True)
class NoAdjustment:
    """The identity adjustment — valid only for a genuinely single hypothesis.

    Retained as an explicit, honest baseline (the ``trials == 1`` case) and for tests;
    an accountant that used it across a broad search would be silently dishonest, which
    is exactly the failure this layer exists to prevent.
    """

    @property
    def version(self) -> str:
        return "none/1.0"

    def adjust(self, base_bar: Decimal, trials: int) -> Decimal:
        if trials < 1:
            raise ContractViolation("trials must be at least 1")
        return base_bar


@dataclass(frozen=True, slots=True)
class ExpectedMaxBar:
    """Penalise the bar by the expected maximum of ``N`` null trials (doc 08 §6.2).

    Under ``N`` independent draws from a zero-edge (null) distribution, the expected best
    grows like ``sqrt(2 * ln N)`` (extreme-value theory; the same intuition underlies the
    deflated-Sharpe reasoning of Bailey & López de Prado). So a best-of-N result must clear
    a bar raised by ``null_std * sqrt(2 * ln N)`` above the single-hypothesis bar to be
    credited as real rather than as the luckiest of many tries. At ``N == 1`` the penalty is
    zero and the bar is unchanged.

    This is a deliberately simple, documented v1 method (doc 08 §12 open item 2), chosen for
    being monotone, defensible, and fully deterministic (Decimal ``ln``/``sqrt`` under the
    pinned context). ``null_std`` — the per-trial standard deviation of the score under the
    null — is a build-phase parameter.
    """

    null_std: Decimal = Decimal(1)

    def __post_init__(self) -> None:
        if self.null_std < 0:
            raise ContractViolation("null_std cannot be negative")

    @property
    def version(self) -> str:
        return f"expected-max-of-n/{self.null_std}/1.0"

    def adjust(self, base_bar: Decimal, trials: int) -> Decimal:
        if trials < 1:
            raise ContractViolation("trials must be at least 1")
        if trials == 1:
            return base_bar
        penalty = self.null_std * (Decimal(2) * Decimal(trials).ln()).sqrt()
        return base_bar + penalty


# --- The verdict and the accountant -------------------------------------------


@dataclass(frozen=True, slots=True)
class MultipleTestingVerdict:
    """Whether a candidate score clears its multiple-testing-adjusted bar (doc 08 §6).

    Carries everything a recorded advancement decision needs: the raw score, the single-
    hypothesis ``base_bar``, the ``required_bar`` after adjustment, the ``breadth`` that
    justified it, and the ``adjustment_version`` that produced it — so the honesty of the
    judgment is itself auditable knowledge (doc 08 §7.4).
    """

    passed: bool
    score: Decimal
    base_bar: Decimal
    required_bar: Decimal
    breadth: SearchBreadth
    adjustment_version: str

    @property
    def reason(self) -> str:
        if self.passed:
            return (
                f"score {self.score} cleared the {self.required_bar} bar adjusted for "
                f"{self.breadth.trials} trials"
            )
        return (
            f"score {self.score} did not clear the {self.required_bar} bar adjusted for "
            f"{self.breadth.trials} trials (single-hypothesis bar was {self.base_bar})"
        )


class MultipleTestingAccountant:
    """Applies the adjusted advancement bar over a registered search (doc 08 §6.3).

    Composes the Experiment Manager's lineage/count (registry + ledger) with a pluggable
    :class:`MultipleTestingAdjustment`. It measures a hypothesis family's breadth and judges
    a candidate score against the breadth-adjusted bar. It never runs experiments or computes
    the score itself — the score comes from Analytics (doc 11); this layer only decides how
    high the bar must be given how much was tried.
    """

    def __init__(
        self,
        registry: HypothesisRegistry,
        ledger: ExperimentLedger,
        adjustment: MultipleTestingAdjustment,
    ) -> None:
        self._registry = registry
        self._ledger = ledger
        self._adjustment = adjustment

    def breadth(self, hypothesis_id: HypothesisId) -> SearchBreadth:
        """Measure the search breadth of ``hypothesis_id``'s whole family."""

        root = self._family_root(hypothesis_id)
        members = self._family_members(root)
        runs_tried = 0
        hypotheses_tried = 0
        for member in members:
            member_runs = len(self._ledger.for_hypothesis(member))
            runs_tried += member_runs
            if member_runs > 0:
                hypotheses_tried += 1
        return SearchBreadth(
            family_root=root,
            hypotheses_registered=len(members),
            hypotheses_tried=hypotheses_tried,
            runs_tried=runs_tried,
        )

    def required_bar(self, hypothesis_id: HypothesisId, base_bar: Decimal) -> Decimal:
        breadth = self.breadth(hypothesis_id)
        return self._adjustment.adjust(base_bar, breadth.trials)

    def evaluate(
        self, hypothesis_id: HypothesisId, score: Decimal, base_bar: Decimal
    ) -> MultipleTestingVerdict:
        """Judge ``score`` against the breadth-adjusted bar for this hypothesis."""

        breadth = self.breadth(hypothesis_id)
        required = self._adjustment.adjust(base_bar, breadth.trials)
        return MultipleTestingVerdict(
            passed=score >= required,
            score=score,
            base_bar=base_bar,
            required_bar=required,
            breadth=breadth,
            adjustment_version=self._adjustment.version,
        )

    def _family_root(self, hypothesis_id: HypothesisId) -> HypothesisId:
        record = self._registry.get(hypothesis_id)
        seen = {record.hypothesis_id}
        while record.parent_id is not None:
            if record.parent_id in seen:  # defensive: registry forbids cycles, assert it
                raise ContractViolation("hypothesis lineage contains a cycle")
            record = self._registry.get(record.parent_id)
            seen.add(record.hypothesis_id)
        return record.hypothesis_id

    def _family_members(self, root: HypothesisId) -> Sequence[HypothesisId]:
        all_records = self._registry.all()
        members = {root}
        # Descendants are reachable transitively via parent_id; iterate to a fixed point.
        changed = True
        while changed:
            changed = False
            for record in all_records:
                if (
                    record.parent_id is not None
                    and record.parent_id in members
                    and record.hypothesis_id not in members
                ):
                    members.add(record.hypothesis_id)
                    changed = True
        return tuple(sorted(members, key=lambda hid: hid.value))
