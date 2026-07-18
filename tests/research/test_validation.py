"""Walk-forward / out-of-sample validation tests (doc 08 §5, §11).

The invariants under test are doc 08 §11's validation mandates: windowing that never
skips or fabricates folds, a structurally-closed train/test leakage surface (a fittable
strategy's fit sees only training instants; the runner evaluates only test instants), and
out-of-sample-only reporting (in-sample fit can never masquerade as the result).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from athena.domain.strategy import BuyAndHoldStrategy, Intent, Observation, Strategy
from athena.foundation.core.errors import ContractViolation
from athena.foundation.core.identifiers import Symbol
from athena.research.analytics import EquityPoint, InMemorySubstrate, RunSubstrate
from athena.research.validation import (
    WalkForwardPolicy,
    WalkForwardValidator,
    WalkForwardWindow,
    generate_windows,
)

_SYM = Symbol("INFY")
_EPOCH = datetime(2024, 1, 1, 15, 30, tzinfo=UTC)


def _calendar(days: int) -> tuple[datetime, ...]:
    return tuple(_EPOCH + timedelta(days=offset) for offset in range(days))


class _RecordingRunner:
    """A BacktestRunner that records every (strategy, calendar) it was asked to replay.

    Returns a substrate with one equity point per instant it was handed, so tests can
    assert both *what* it was asked to run and that combined OOS aggregates test instants.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[Strategy, tuple[datetime, ...]]] = []

    def run(self, strategy: Strategy, calendar: Sequence[datetime]) -> RunSubstrate:
        instants = tuple(calendar)
        self.calls.append((strategy, instants))
        points = [EquityPoint(at=moment, value=Decimal(100)) for moment in instants]
        return InMemorySubstrate(points, [])


class _RecordingFittable:
    """A fittable strategy that records the exact instants its fit was handed."""

    def __init__(self) -> None:
        self.fit_calls: list[tuple[datetime, ...]] = []

    def fit(self, train: Sequence[datetime]) -> Strategy:
        self.fit_calls.append(tuple(train))
        return BuyAndHoldStrategy(_SYM)

    def evaluate(self, as_of: datetime, observation: Observation) -> Intent:
        return Intent(target_weights={_SYM: Decimal(1)})


# --- Window generation --------------------------------------------------------


def test_windows_tile_out_of_sample_without_overlap_or_gap() -> None:
    windows = generate_windows(
        _calendar(10), WalkForwardPolicy(train_size=3, test_size=2)
    )
    # 3-train + 2-test, step defaults to test_size=2: OOS windows tile forward. The
    # final day (9) cannot anchor a full 2-day test, so it is honestly dropped.
    assert len(windows) == 3
    test_starts = [window.test[0] for window in windows]
    assert test_starts == [_EPOCH + timedelta(days=day) for day in (3, 5, 7)]
    # No out-of-sample instant is ever judged twice.
    all_test = [moment for window in windows for moment in window.test]
    assert len(all_test) == len(set(all_test))


def test_purge_drops_instants_at_the_train_test_boundary() -> None:
    windows = generate_windows(
        _calendar(12), WalkForwardPolicy(train_size=4, test_size=2, purge=1)
    )
    window = windows[0]
    # Train ends at index 3 (day 3); purge=1 drops day 4; test starts at day 5.
    assert window.train[-1] == _EPOCH + timedelta(days=3)
    assert window.test[0] == _EPOCH + timedelta(days=5)


def test_embargo_inserts_a_gap_between_folds() -> None:
    without = generate_windows(
        _calendar(12), WalkForwardPolicy(train_size=3, test_size=2, embargo=0)
    )
    with_embargo = generate_windows(
        _calendar(12), WalkForwardPolicy(train_size=3, test_size=2, embargo=2)
    )
    assert len(with_embargo) < len(without)


def test_calendar_too_short_is_an_explicit_failure() -> None:
    with pytest.raises(ContractViolation, match="too short"):
        generate_windows(_calendar(3), WalkForwardPolicy(train_size=3, test_size=2))


def test_generation_rejects_unordered_or_naive_calendars() -> None:
    naive = (datetime(2024, 1, 1, 15, 30), datetime(2024, 1, 2, 15, 30))  # noqa: DTZ001
    with pytest.raises(ContractViolation, match="timezone-aware"):
        generate_windows(naive, WalkForwardPolicy(train_size=1, test_size=1))
    descending = (_EPOCH + timedelta(days=1), _EPOCH)
    with pytest.raises(ContractViolation, match="ascending"):
        generate_windows(descending, WalkForwardPolicy(train_size=1, test_size=1))


# --- Window and policy invariants ---------------------------------------------


def test_window_requires_non_empty_test() -> None:
    with pytest.raises(ContractViolation, match="non-empty test"):
        WalkForwardWindow(train=(_EPOCH,), test=())


def test_window_forbids_training_at_or_after_test() -> None:
    with pytest.raises(ContractViolation, match="strictly before"):
        WalkForwardWindow(
            train=(_EPOCH + timedelta(days=5),), test=(_EPOCH + timedelta(days=5),)
        )


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"train_size": 0, "test_size": 1}, "train_size"),
        ({"train_size": 1, "test_size": 0}, "test_size"),
        ({"train_size": 1, "test_size": 1, "step": 0}, "step"),
        ({"train_size": 1, "test_size": 1, "purge": -1}, "purge"),
        ({"train_size": 1, "test_size": 1, "embargo": -1}, "embargo"),
    ],
)
def test_policy_validation(kwargs: dict[str, int], match: str) -> None:
    with pytest.raises(ContractViolation, match=match):
        WalkForwardPolicy(**kwargs)


# --- Leakage surface (the point of this layer) --------------------------------


def test_fit_only_ever_sees_training_instants() -> None:
    runner = _RecordingRunner()
    strategy = _RecordingFittable()
    policy = WalkForwardPolicy(train_size=3, test_size=2)
    report = WalkForwardValidator(runner).validate(strategy, _calendar(10), policy)

    windows = [result.window for result in report.results]
    # Every fit received exactly its window's train instants — and never a test instant.
    for fit_instants, window in zip(strategy.fit_calls, windows, strict=True):
        assert fit_instants == window.train
        assert not (set(fit_instants) & set(window.test))


def test_runner_only_ever_evaluates_test_instants() -> None:
    runner = _RecordingRunner()
    strategy = _RecordingFittable()
    policy = WalkForwardPolicy(train_size=3, test_size=2)
    report = WalkForwardValidator(runner).validate(strategy, _calendar(10), policy)

    windows = [result.window for result in report.results]
    evaluated = [instants for _, instants in runner.calls]
    for evaluated_instants, window in zip(evaluated, windows, strict=True):
        assert evaluated_instants == window.test


def test_window_forbids_empty_training_side() -> None:
    # The empty-train fail-loud path is exercised at the public window boundary, not by
    # reaching into a private helper: a walk-forward fold with nothing to learn from is
    # rejected at construction, so no fittable strategy can ever be handed an empty train.
    with pytest.raises(ContractViolation, match="non-empty training"):
        WalkForwardWindow(train=(), test=(_EPOCH,))


def test_stateless_strategy_needs_no_fit() -> None:
    runner = _RecordingRunner()
    strategy = BuyAndHoldStrategy(_SYM)
    policy = WalkForwardPolicy(train_size=3, test_size=2)
    report = WalkForwardValidator(runner).validate(strategy, _calendar(10), policy)
    # The very strategy injected is the one evaluated — nothing was fit.
    assert all(evaluated_strategy is strategy for evaluated_strategy, _ in runner.calls)
    assert len(report.results) == 3


# --- Out-of-sample discipline -------------------------------------------------


def test_report_combines_only_out_of_sample_substrate() -> None:
    runner = _RecordingRunner()
    strategy = BuyAndHoldStrategy(_SYM)
    policy = WalkForwardPolicy(train_size=3, test_size=2)
    report = WalkForwardValidator(runner).validate(strategy, _calendar(10), policy)

    combined_instants = {point.at for point in report.combined_oos.equity_curve()}
    expected_test_instants = {
        moment for result in report.results for moment in result.window.test
    }
    assert combined_instants == expected_test_instants
    # Within any single window, no instant is both trained on and tested on. (Across
    # folds, an earlier fold's test legitimately becomes a later fold's train — that is
    # exactly what walk-forward does; the leakage guarantee is per-window.)
    for result in report.results:
        assert not (set(result.window.train) & set(result.window.test))


def test_in_sample_diagnostic_is_separate_and_replays_training() -> None:
    runner = _RecordingRunner()
    strategy = BuyAndHoldStrategy(_SYM)
    policy = WalkForwardPolicy(train_size=3, test_size=2)
    validator = WalkForwardValidator(runner)

    diagnostics = validator.in_sample_diagnostic(strategy, _calendar(10), policy)
    for result in diagnostics:
        replayed = {point.at for point in result.oos_substrate.equity_curve()}
        assert replayed == set(result.window.train)
