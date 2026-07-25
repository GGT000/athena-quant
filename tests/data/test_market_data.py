"""Market-data port tests (doc 02): point-in-time access is the anti-lookahead seam."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from algroww.data.market_data import Bar, ExecutionQuote, InMemoryMarketData
from algroww.foundation.core.errors import ContractViolation, DataError
from algroww.foundation.core.identifiers import Symbol

_SYM = Symbol("INFY")


def _bar(day: int, *, open_: str, close: str) -> Bar:
    return Bar(
        symbol=_SYM,
        session=date(2024, 1, day),
        open_time=datetime(2024, 1, day, 9, 15, tzinfo=UTC),
        close_time=datetime(2024, 1, day, 15, 30, tzinfo=UTC),
        open=Decimal(open_),
        high=Decimal("999"),
        low=Decimal("1"),
        close=Decimal(close),
        volume=1000,
    )


def _series() -> InMemoryMarketData:
    return InMemoryMarketData(
        [
            _bar(1, open_="100", close="101"),
            _bar(2, open_="102", close="103"),
            _bar(3, open_="104", close="105"),
        ]
    )


def test_bar_as_of_returns_latest_knowable_bar() -> None:
    data = _series()
    # At the close of session 2, the latest knowable bar is session 2.
    as_of = datetime(2024, 1, 2, 15, 30, tzinfo=UTC)
    bar = data.bar_as_of(_SYM, as_of)
    assert bar is not None
    assert bar.session == date(2024, 1, 2)
    assert bar.close == Decimal("103")


def test_bar_as_of_never_returns_a_future_bar() -> None:
    data = _series()
    # One second before session 3 closes, session 3 is not yet knowable.
    as_of = datetime(2024, 1, 3, 15, 29, 59, tzinfo=UTC)
    bar = data.bar_as_of(_SYM, as_of)
    assert bar is not None
    assert bar.session == date(2024, 1, 2)


def test_bar_as_of_is_none_before_any_data() -> None:
    data = _series()
    assert data.bar_as_of(_SYM, datetime(2023, 12, 31, tzinfo=UTC)) is None


def test_bar_as_of_unknown_symbol_is_none() -> None:
    data = _series()
    assert data.bar_as_of(Symbol("UNKNOWN"), datetime(2024, 1, 2, 16, tzinfo=UTC)) is None


def test_first_open_after_returns_next_session_open() -> None:
    data = _series()
    # Decided at session 1 close -> next feasible open is session 2's open.
    quote = data.first_open_after(_SYM, datetime(2024, 1, 1, 15, 30, tzinfo=UTC))
    assert quote == ExecutionQuote(
        at=datetime(2024, 1, 2, 9, 15, tzinfo=UTC), price=Decimal("102")
    )


def test_first_open_after_is_none_past_the_last_session() -> None:
    data = _series()
    assert data.first_open_after(_SYM, datetime(2024, 1, 3, 15, 30, tzinfo=UTC)) is None


def test_history_as_of_returns_only_knowable_bars_ascending() -> None:
    data = _series()
    # At close of session 2, sessions 1 and 2 are knowable, in ascending order.
    history = data.history_as_of(_SYM, datetime(2024, 1, 2, 15, 30, tzinfo=UTC))
    assert [bar.session for bar in history] == [date(2024, 1, 1), date(2024, 1, 2)]


def test_history_as_of_last_element_matches_bar_as_of() -> None:
    data = _series()
    as_of = datetime(2024, 1, 3, 15, 30, tzinfo=UTC)
    history = data.history_as_of(_SYM, as_of)
    assert history[-1] == data.bar_as_of(_SYM, as_of)


def test_history_as_of_is_empty_before_any_data() -> None:
    data = _series()
    assert data.history_as_of(_SYM, datetime(2023, 12, 31, tzinfo=UTC)) == ()


def test_history_as_of_rejects_naive_datetime() -> None:
    data = _series()
    with pytest.raises(ContractViolation):
        data.history_as_of(_SYM, datetime(2024, 1, 2, 16))  # noqa: DTZ001 — intentional


def test_naive_datetime_is_rejected() -> None:
    data = _series()
    with pytest.raises(ContractViolation):
        data.bar_as_of(_SYM, datetime(2024, 1, 2, 16))  # noqa: DTZ001 — intentional


def test_duplicate_session_bar_is_rejected() -> None:
    with pytest.raises(DataError):
        InMemoryMarketData([_bar(1, open_="100", close="101"), _bar(1, open_="1", close="2")])


def test_bar_rejects_close_time_before_open_time() -> None:
    with pytest.raises(ContractViolation):
        Bar(
            symbol=_SYM,
            session=date(2024, 1, 1),
            open_time=datetime(2024, 1, 1, 15, 30, tzinfo=UTC),
            close_time=datetime(2024, 1, 1, 9, 15, tzinfo=UTC),
            open=Decimal("100"),
            high=Decimal("101"),
            low=Decimal("99"),
            close=Decimal("100"),
            volume=1,
        )


def test_bar_rejects_non_positive_price() -> None:
    with pytest.raises(ContractViolation):
        _bar(1, open_="0", close="101")
