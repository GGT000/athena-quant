"""Error-taxonomy tests (doc 09 §4.5): every Algroww error is catchable as one
base, and risk rejection is deliberately absent (it is control flow, not error).
"""

from __future__ import annotations

import algroww.foundation.core.errors as errors
from algroww.foundation.core.errors import (
    AlgrowwError,
    BrokerAuthError,
    BrokerError,
    BrokerUnavailable,
    ClockError,
    ConfigurationError,
    ContractViolation,
    DataError,
    OrderRejected,
    StorageIntegrityError,
)

_CONCRETE = [
    ConfigurationError,
    ContractViolation,
    DataError,
    BrokerError,
    OrderRejected,
    BrokerUnavailable,
    BrokerAuthError,
    StorageIntegrityError,
    ClockError,
]

_BROKER_TAXONOMY = [OrderRejected, BrokerUnavailable, BrokerAuthError]


def test_all_errors_derive_from_algroww_error() -> None:
    for error_type in _CONCRETE:
        assert issubclass(error_type, AlgrowwError)


def test_algroww_error_is_an_exception() -> None:
    assert issubclass(AlgrowwError, Exception)


def test_neutral_broker_taxonomy_derives_from_broker_error() -> None:
    # The neutral broker error taxonomy (doc 06 §5.2) is a family under BrokerError,
    # so a fail-safe handler can catch every broker failure with the base type while
    # still classifying the shape (rejected / unavailable / auth) when it matters.
    for error_type in _BROKER_TAXONOMY:
        assert issubclass(error_type, BrokerError)


def test_risk_rejection_is_not_an_error_type() -> None:
    # Risk rejections are normal, recorded control flow (doc 01 §11), so no such
    # exception exists in the taxonomy. This test pins that decision.
    assert not hasattr(errors, "RiskRejection")
    assert not hasattr(errors, "RiskRejectionError")
