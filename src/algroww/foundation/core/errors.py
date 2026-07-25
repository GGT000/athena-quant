"""The shared, typed error taxonomy (doc 09 §4.5; doc 01 §11).

Core Infrastructure owns this taxonomy. Adapters translate vendor/broker
failures into these types at the boundary, so inner subsystems never see foreign
error types. The taxonomy is *mechanism*: it names the shape of a failure. What
to do about a failure (halt the backtest, trip the kill-switch, reject a target)
is each subsystem's *policy*, decided above this layer.

Note on risk rejections: a target rejected by the Risk Engine is **normal,
recorded control flow, not an error** (doc 01 §11). It is therefore modelled as a
value outcome in the domain ring (doc 05), never as an exception here.
"""

from __future__ import annotations


class AlgrowwError(Exception):
    """Base of every Algroww-defined error.

    Catching ``AlgrowwError`` catches exactly the failures Algroww raises on
    purpose, and never accidentally swallows a foreign exception that an adapter
    failed to translate at its boundary.
    """


class ConfigurationError(AlgrowwError):
    """Configuration is missing, malformed, or internally inconsistent.

    Raised during the composition root's fail-fast validation, before any run
    begins (doc 09 §4.2 step 1, §5.3). Also raised when a required secret
    *reference* cannot be resolved (doc 09 §5.4).
    """


class ContractViolation(AlgrowwError):
    """A caller broke a port's stated contract.

    Signals a programming error (e.g., a naive ``datetime`` handed to the clock,
    an empty identifier) rather than a data or environment problem. These should
    surface loudly and be fixed in code, not handled at runtime.
    """


class DataError(AlgrowwError):
    """Market/reference data is missing, malformed, or violates a point-in-time
    invariant (doc 02).

    In the research path this is fail-fast-and-halt: a plausible wrong number is
    the worst outcome in research, so the system refuses to continue past a data
    inconsistency (doc 01 §11).
    """


class BrokerError(AlgrowwError):
    """A broker/execution-venue interaction failed.

    Broker adapters translate venue-specific failures into this type at the
    boundary (doc 06). In the live path, handling is fail-safe: stop taking new
    action, signal a halt, and alert (doc 01 §11).

    This is the *root* of the neutral broker error taxonomy (doc 06 §5.2): the
    subclasses below name the *shape* of a broker failure in vendor-neutral terms
    so the Execution Engine reasons about failures without ever seeing a specific
    broker's error codes. An adapter that cannot classify a failure raises this
    base type — still fail-safe, just unclassified.
    """


class OrderRejected(BrokerError):
    """The venue accepted the request but *refused* the order.

    A definite, non-ambiguous negative outcome (e.g. insufficient margin, a
    disallowed instrument, a price band breach). The order did **not** enter the
    book, so there is nothing to reconcile away — but the refusal is a loud,
    recorded event, never a silent drop (doc 06 §4.3, §7).
    """


class BrokerUnavailable(BrokerError):
    """The venue could not be reached or did not answer in time.

    Connectivity loss, a timeout, or an outage. The order's true state is
    **unknown**, so the fail-safe response is to halt new action and reconcile
    against broker-reported truth before proceeding — never a blind retry that
    could double an order or act on a phantom fill (doc 06 §7; ADR-0005).
    """


class BrokerAuthError(BrokerError):
    """Authentication with the venue failed or the session is not authorised.

    Raised when a credential/token is absent, expired, or rejected — most
    concretely, an Upstox OAuth token that failed its pre-market refresh (doc 06
    §5.3). Trading on an unauthenticated session is forbidden: this is a fail-safe
    halt, not a silent proceed.
    """


class StorageIntegrityError(AlgrowwError):
    """A persisted invariant (append-only / versioned history) was violated
    (doc 09 §8.3).

    Treated as a top-severity fault because it threatens reproducibility itself
    (doc 09 §10).
    """


class ClockError(AlgrowwError):
    """The time source cannot be trusted.

    Raised when simulated time would move backward, or when the live wall clock's
    NTP synchronisation is stale. A stale or inconsistent clock is a fail-safe
    halt rather than a silent proceed, because fill-timestamp reconciliation and
    session-boundary correctness depend on an accurate clock (doc 09 §4.3).
    """
