"""Validation orchestration (doc 08 §5): walk-forward / out-of-sample designs.

Doc 03 §9 deliberately gave the Backtesting Engine only the *single-run primitive* and
reserved *experimental design across runs* for the Research Engine. This module is that
reservation redeemed. It composes deterministic single runs into honest walk-forward /
out-of-sample designs, and it does so under three non-negotiable disciplines from doc 08:

- **Orchestrate, never reimplement (doc 08 §2, §3).** The validator decides *which*
  windows to replay and *what they mean*; the injected :class:`BacktestRunner` (the
  Backtesting Engine, doc 03) supplies the honest per-window replay. The validator computes
  no features, signals, or metrics — metric computation belongs to Analytics (doc 11), a
  separation preserved so metric definitions stay evolvable.
- **Out-of-sample discipline (doc 08 §5.1).** Reported performance is *always*
  out-of-sample. A :class:`WalkForwardReport` exposes only the OOS substrate; there is no
  field on it that could present an in-sample fit as the expected result. In-sample
  diagnostics, when wanted, are obtained through the explicitly-named
  :meth:`WalkForwardValidator.in_sample_diagnostic`, never silently mixed into the headline.
- **The train/test boundary is a leakage surface (doc 08 §5.3).** Because doc 02 guarantees
  point-in-time data and doc 03 guarantees per-run lookahead-freedom, the remaining leakage
  risk lives here, at the experimental-design boundary. The validator closes it
  *structurally*: a :class:`Fittable` strategy's ``fit`` is only ever handed a window's
  training instants, and the runner is only ever asked to evaluate a window's test instants.
  There is no code path by which a test instant reaches training, and ``purge``/``embargo``
  buffers separate the two in time. Leakage is made unrepresentable, not merely discouraged.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from algroww.domain.strategy import Strategy
from algroww.execution.broker import Fill
from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import StrategyId
from algroww.research.analytics import EquityPoint, InMemorySubstrate, RunSubstrate


def _require_aware(moment: datetime, what: str) -> None:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ContractViolation(f"{what} must be timezone-aware")


def _require_ascending(instants: Sequence[datetime], what: str) -> None:
    for earlier, later in zip(instants, instants[1:], strict=False):
        if later <= earlier:
            raise ContractViolation(f"{what} must be strictly ascending in time")


# --- The window (a structurally leakage-free train/test split) ----------------


@dataclass(frozen=True, slots=True)
class WalkForwardWindow:
    """One train/test split of the decision calendar (doc 08 §5.2).

    Windows carry the *actual decision instants* of each side rather than mere bounds,
    which is what makes leakage unrepresentable: the validator hands ``train`` to a
    fittable strategy and ``test`` to the runner, and the two share no instant. Both
    sides are always non-empty: the test side is the out-of-sample surface that gives
    the window meaning, and the train side is the fit surface a walk-forward fold is
    defined by — a fold with nothing to learn from is not a walk-forward fold at all.
    (Stateless strategies still evaluate cleanly: they do not implement :class:`Fittable`,
    so their non-empty train side is simply never consulted.)
    """

    train: tuple[datetime, ...]
    test: tuple[datetime, ...]

    def __post_init__(self) -> None:
        if not self.train:
            raise ContractViolation("a walk-forward window must have a non-empty training side")
        if not self.test:
            raise ContractViolation("a walk-forward window must have a non-empty test side")
        for moment in self.train:
            _require_aware(moment, "train instant")
        for moment in self.test:
            _require_aware(moment, "test instant")
        _require_ascending(self.train, "train instants")
        _require_ascending(self.test, "test instants")
        if self.train and max(self.train) >= min(self.test):
            raise ContractViolation(
                "every training instant must fall strictly before every test instant"
            )
        overlap = set(self.train) & set(self.test)
        if overlap:
            raise ContractViolation("train and test windows must be disjoint")


@dataclass(frozen=True, slots=True)
class WalkForwardPolicy:
    """The windowing policy the Research Engine owns (doc 08 §5.2).

    ``train_size``/``test_size`` are counts of decision instants; ``step`` is the roll
    cadence between folds (defaulting to ``test_size`` so out-of-sample windows tile
    forward without overlap or gap). ``purge`` drops instants at the train/test boundary
    — the buffer that prevents label/feature overlap leaking across the split — and
    ``embargo`` adds a gap between one fold's test and the next fold's training start.
    The specific v1 defaults (window sizes, cadence, buffer lengths) are a build choice
    (doc 08 §12 open item 3); the *existence* of the leakage buffers is fixed by §5.3.
    """

    train_size: int
    test_size: int
    step: int | None = None
    purge: int = 0
    embargo: int = 0

    def __post_init__(self) -> None:
        if self.train_size < 1:
            raise ContractViolation("train_size must be at least 1")
        if self.test_size < 1:
            raise ContractViolation("test_size must be at least 1")
        if self.step is not None and self.step < 1:
            raise ContractViolation("step, when given, must be at least 1")
        if self.purge < 0:
            raise ContractViolation("purge cannot be negative")
        if self.embargo < 0:
            raise ContractViolation("embargo cannot be negative")

    @property
    def effective_step(self) -> int:
        return self.step if self.step is not None else self.test_size


def generate_windows(
    calendar: Sequence[datetime], policy: WalkForwardPolicy
) -> tuple[WalkForwardWindow, ...]:
    """Slice an ordered decision calendar into rolling walk-forward windows.

    Fails loudly (doc 08 §10) if the calendar is not strictly ascending / timezone-aware,
    or is too short to form even one full window — an honest "insufficient data" state,
    never a silently truncated or fabricated fold.
    """

    instants = tuple(calendar)
    for moment in instants:
        _require_aware(moment, "calendar instant")
    _require_ascending(instants, "calendar")

    step = policy.effective_step
    n = len(instants)
    windows: list[WalkForwardWindow] = []
    start = 0
    while True:
        train_end = start + policy.train_size  # exclusive
        test_start = train_end + policy.purge
        test_end = test_start + policy.test_size  # exclusive
        if test_end > n:
            break
        windows.append(
            WalkForwardWindow(
                train=instants[start:train_end],
                test=instants[test_start:test_end],
            )
        )
        start += step + policy.embargo

    if not windows:
        raise ContractViolation(
            "calendar is too short to form even one walk-forward window under this policy"
        )
    return tuple(windows)


# --- The composed run primitive and the optional fit seam ---------------------


@runtime_checkable
class BacktestRunner(Protocol):
    """The per-window replay the validator composes (doc 08 §5.2).

    This is the seam onto the Backtesting Engine's single-run primitive (doc 03 §9): given
    a strategy and a calendar of decision instants, produce the run's recorded
    :class:`RunSubstrate`. Injecting it (rather than constructing an engine inline) keeps the
    orchestration layer decoupled and testable, and lets the real engine, a paper/live
    runner, or a fixture stand behind the same contract.
    """

    def run(self, strategy: Strategy, calendar: Sequence[datetime]) -> RunSubstrate: ...


@runtime_checkable
class MultiStrategyBacktestRunner(Protocol):
    """The multi-strategy peer of :class:`BacktestRunner` (doc 08 §5.2, doc 05 §4.2).

    Same seam, wider payload: given a *mapping* of strategies and a calendar of decision
    instants, produce the run's recorded :class:`RunSubstrate`. This is the shape the
    :class:`~algroww.domain.backtesting.MultiStrategyBacktestingEngine` presents once its
    :class:`~algroww.domain.backtesting.BacktestResult` is viewed as substrate (its
    ``equity_points`` and ``fills``), so the many-strategy driver is walk-forward
    validatable exactly as the single-strategy one is. Keeping it a distinct Protocol
    (rather than widening ``BacktestRunner``) preserves the single-strategy contract
    unchanged while letting the same validator machinery drive either arity.
    """

    def run(
        self, strategies: Mapping[StrategyId, Strategy], calendar: Sequence[datetime]
    ) -> RunSubstrate: ...


@runtime_checkable
class Fittable(Protocol):
    """A strategy (or model, doc 04 §7.3) that must be fit before it can be evaluated.

    ``fit`` receives *only* a training window's instants and returns the fitted strategy to
    evaluate on the subsequent test window. Stateless strategies simply do not implement
    this Protocol and are evaluated directly — there is nothing to fit, so nothing to leak.
    """

    def fit(self, train: Sequence[datetime]) -> Strategy: ...


# --- The report (out-of-sample only) ------------------------------------------


@dataclass(frozen=True, slots=True)
class WindowResult:
    """The out-of-sample substrate a single walk-forward fold produced."""

    window: WalkForwardWindow
    oos_substrate: RunSubstrate


@dataclass(frozen=True, slots=True)
class WalkForwardReport:
    """The result of a walk-forward validation — deliberately out-of-sample only.

    ``combined_oos`` is the chronological concatenation of every fold's out-of-sample
    substrate, offered as a convenience for Analytics (doc 11) to compute aggregate OOS
    metrics; it is a collection of per-window OOS fact, not a compounded portfolio equity
    curve (stitching semantics belong to Analytics). Crucially, there is *no* field here
    that carries in-sample performance — §5.1's discipline is encoded in the type itself.
    """

    results: tuple[WindowResult, ...]
    combined_oos: RunSubstrate


# --- The shared orchestration (one loop, both arities) ------------------------


def _fit_strategy(strategy: Strategy, train: Sequence[datetime]) -> Strategy:
    if isinstance(strategy, Fittable):
        # fit sees only the training instants — the structural leakage guarantee. The
        # window guarantees train is non-empty, so an honest fit surface always exists.
        return strategy.fit(train)
    return strategy


def _combine(substrates: Iterable[RunSubstrate]) -> RunSubstrate:
    equity: list[EquityPoint] = []
    fills: list[Fill] = []
    for substrate in substrates:
        equity.extend(substrate.equity_curve())
        fills.extend(substrate.fills())
    # Sort fills chronologically to match InMemorySubstrate's equity-curve treatment,
    # so the combined substrate is time-ordered regardless of fold concatenation order.
    fills.sort(key=lambda fill: fill.fill_time)
    return InMemorySubstrate(equity, fills)


def _replay_windows[Payload](
    windows: Sequence[WalkForwardWindow],
    *,
    fit_for_window: Callable[[WalkForwardWindow], Payload],
    run: Callable[[Payload, Sequence[datetime]], RunSubstrate],
    side: Callable[[WalkForwardWindow], Sequence[datetime]],
) -> tuple[WindowResult, ...]:
    """The one walk-forward loop both validators share (mirrors ``_drive``, doc 03 §6).

    The only pluggable steps are ``fit_for_window`` (how a window's *training* instants
    produce the payload to replay — a single fitted strategy, or a mapping of them) and
    ``run`` (how that payload is replayed over a set of instants). ``side`` selects which
    instants the runner sees: a window's ``test`` for out-of-sample validation, or its
    ``train`` for the in-sample diagnostic. The leakage-surface closure lives here, once:
    the runner is only ever handed ``side(window)``, and fitting only ever sees
    ``window.train``, so neither arity can drift into leaking.
    """
    results: list[WindowResult] = []
    for window in windows:
        payload = fit_for_window(window)
        substrate = run(payload, side(window))
        results.append(WindowResult(window=window, oos_substrate=substrate))
    return tuple(results)


def _test_side(window: WalkForwardWindow) -> Sequence[datetime]:
    return window.test


def _train_side(window: WalkForwardWindow) -> Sequence[datetime]:
    return window.train


class WalkForwardValidator:
    """Composes single runs into a walk-forward / out-of-sample design (doc 08 §5).

    Owns the windowing policy and the leakage-surface closure; delegates every actual
    replay to the injected :class:`BacktestRunner`. It never computes metrics — it returns
    substrate for Analytics to interpret. :class:`MultiStrategyWalkForwardValidator` is its
    many-strategy peer and runs the identical shared loop; only the payload differs.
    """

    def __init__(self, runner: BacktestRunner) -> None:
        self._runner = runner

    def validate(
        self,
        strategy: Strategy,
        calendar: Sequence[datetime],
        policy: WalkForwardPolicy,
    ) -> WalkForwardReport:
        windows = generate_windows(calendar, policy)
        results = _replay_windows(
            windows,
            fit_for_window=lambda window: _fit_strategy(strategy, window.train),
            run=self._runner.run,
            side=_test_side,
        )
        combined = _combine(result.oos_substrate for result in results)
        return WalkForwardReport(results=results, combined_oos=combined)

    def in_sample_diagnostic(
        self,
        strategy: Strategy,
        calendar: Sequence[datetime],
        policy: WalkForwardPolicy,
    ) -> tuple[WindowResult, ...]:
        """Replay each fold on its *training* window — a diagnostic, never a result.

        Explicitly named and separated from :meth:`validate` so in-sample fit can be
        inspected for overfitting analysis without any risk of it being mistaken for the
        reported (out-of-sample) performance (doc 08 §5.1).
        """

        windows = generate_windows(calendar, policy)
        return _replay_windows(
            windows,
            fit_for_window=lambda window: _fit_strategy(strategy, window.train),
            run=self._runner.run,
            side=_train_side,
        )


class MultiStrategyWalkForwardValidator:
    """The many-strategy peer of :class:`WalkForwardValidator` (doc 08 §5, doc 05 §4.2).

    Validates a *mapping* of strategies as one design: each fold fits every
    :class:`Fittable` strategy on the window's training instants (stateless strategies
    pass through untouched) and hands the whole mapping to the injected
    :class:`MultiStrategyBacktestRunner` to replay out-of-sample. It runs the exact
    shared loop the single-strategy validator does — the leakage closure, out-of-sample
    discipline, and honest fold reporting are one implementation, not two — so the only
    thing that differs from the single-strategy case is the payload's arity.
    """

    def __init__(self, runner: MultiStrategyBacktestRunner) -> None:
        self._runner = runner

    def validate(
        self,
        strategies: Mapping[StrategyId, Strategy],
        calendar: Sequence[datetime],
        policy: WalkForwardPolicy,
    ) -> WalkForwardReport:
        windows = generate_windows(calendar, policy)
        results = _replay_windows(
            windows,
            fit_for_window=lambda window: self._fit_all(strategies, window.train),
            run=self._runner.run,
            side=_test_side,
        )
        combined = _combine(result.oos_substrate for result in results)
        return WalkForwardReport(results=results, combined_oos=combined)

    def in_sample_diagnostic(
        self,
        strategies: Mapping[StrategyId, Strategy],
        calendar: Sequence[datetime],
        policy: WalkForwardPolicy,
    ) -> tuple[WindowResult, ...]:
        """Replay each fold on its *training* window — a diagnostic, never a result.

        The many-strategy mirror of :meth:`WalkForwardValidator.in_sample_diagnostic`,
        kept symmetric so overfitting analysis is available at either arity without the
        in-sample fit ever masquerading as the reported out-of-sample result (doc 08 §5.1).
        """

        windows = generate_windows(calendar, policy)
        return _replay_windows(
            windows,
            fit_for_window=lambda window: self._fit_all(strategies, window.train),
            run=self._runner.run,
            side=_train_side,
        )

    @staticmethod
    def _fit_all(
        strategies: Mapping[StrategyId, Strategy], train: Sequence[datetime]
    ) -> Mapping[StrategyId, Strategy]:
        # Every strategy is fit on the same training instants; each Fittable learns, each
        # stateless one passes through. The mapping's keys are preserved so the runner
        # allocates across exactly the strategies that were validated.
        return {sid: _fit_strategy(strategy, train) for sid, strategy in strategies.items()}
