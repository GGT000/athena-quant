"""Shared identifiers and value types (doc 09 §4.1, §3 "shared value types").

These are immutable, self-validating value objects. They are *mechanism* — they
carry no policy — but they make illegal states unrepresentable: an empty run id
or a blank symbol cannot exist, so subsystems above never have to defend against
one. Using distinct types (rather than bare ``str``) also prevents accidentally
passing a ``StrategyId`` where a ``RunId`` is expected — the type checker
rejects it.
"""

from __future__ import annotations

from dataclasses import dataclass

from algroww.foundation.core.errors import ContractViolation


def _clean_non_empty(value: str, type_name: str) -> str:
    if not isinstance(value, str):
        raise ContractViolation(f"{type_name} must be a str, got {type(value).__name__}")
    cleaned = value.strip()
    if not cleaned:
        raise ContractViolation(f"{type_name} must be non-empty")
    return cleaned


@dataclass(frozen=True, slots=True)
class RunId:
    """Identifies a single run (backtest / paper / live session), doc 07."""

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _clean_non_empty(self.value, "RunId"))

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class ExperimentId:
    """Identifies an experiment / hypothesis test in the ledger, doc 07."""

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _clean_non_empty(self.value, "ExperimentId"))

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class StrategyId:
    """Identifies a strategy (a versioned research artifact), doc 04."""

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _clean_non_empty(self.value, "StrategyId"))

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class HypothesisId:
    """Identifies a research hypothesis in the registry (doc 07 §6)."""

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _clean_non_empty(self.value, "HypothesisId"))

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class Symbol:
    """A tradable-instrument symbol (doc 02).

    Normalised to upper-case with surrounding whitespace stripped, so the same
    instrument always compares equal regardless of input casing.
    """

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _clean_non_empty(self.value, "Symbol").upper())

    def __str__(self) -> str:
        return self.value
