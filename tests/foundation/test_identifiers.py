"""Value-type tests (doc 09 §4.1): identifiers are validated, immutable, and make
illegal states unrepresentable.
"""

from __future__ import annotations

import dataclasses

import pytest

from algroww.foundation.core.errors import ContractViolation
from algroww.foundation.core.identifiers import (
    ExperimentId,
    RunId,
    StrategyId,
    Symbol,
)


@pytest.mark.parametrize("id_type", [RunId, ExperimentId, StrategyId, Symbol])
def test_blank_identifier_is_rejected(id_type: type) -> None:
    with pytest.raises(ContractViolation):
        id_type("   ")


@pytest.mark.parametrize("id_type", [RunId, ExperimentId, StrategyId, Symbol])
def test_identifier_is_frozen(id_type: type) -> None:
    identifier = id_type("abc")
    with pytest.raises(dataclasses.FrozenInstanceError):
        identifier.value = "other"


def test_identifier_strips_whitespace() -> None:
    assert RunId("  run-1  ").value == "run-1"


def test_symbol_normalises_to_upper_case() -> None:
    assert Symbol(" reliance ").value == "RELIANCE"
    assert Symbol("infy") == Symbol("INFY")


def test_distinct_id_types_are_not_equal_even_with_same_value() -> None:
    # Intentional cross-type comparison: distinct identifier types must never
    # compare equal even with identical underlying values.
    assert RunId("x") != StrategyId("x")  # type: ignore[comparison-overlap]


def test_str_returns_underlying_value() -> None:
    assert str(ExperimentId("exp-7")) == "exp-7"
