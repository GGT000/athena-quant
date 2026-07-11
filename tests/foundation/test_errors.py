"""Error-taxonomy tests (doc 09 §4.5): every Athena error is catchable as one
base, and risk rejection is deliberately absent (it is control flow, not error).
"""

from __future__ import annotations

import athena.foundation.core.errors as errors
from athena.foundation.core.errors import (
    AthenaError,
    BrokerError,
    ClockError,
    ConfigurationError,
    ContractViolation,
    DataError,
    StorageIntegrityError,
)

_CONCRETE = [
    ConfigurationError,
    ContractViolation,
    DataError,
    BrokerError,
    StorageIntegrityError,
    ClockError,
]


def test_all_errors_derive_from_athena_error() -> None:
    for error_type in _CONCRETE:
        assert issubclass(error_type, AthenaError)


def test_athena_error_is_an_exception() -> None:
    assert issubclass(AthenaError, Exception)


def test_risk_rejection_is_not_an_error_type() -> None:
    # Risk rejections are normal, recorded control flow (doc 01 §11), so no such
    # exception exists in the taxonomy. This test pins that decision.
    assert not hasattr(errors, "RiskRejection")
    assert not hasattr(errors, "RiskRejectionError")
