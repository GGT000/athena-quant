"""Typed, validated run configuration (doc 09 §5).

Configuration is the single source of truth for run parameters, validated once at
the edge and injected — never fetched globally from deep code. Mode
(backtest/paper/live) lives here as *data*, resolved into wiring at the
composition root; no subsystem branches on it (doc 09 §5.3).

This module deliberately does not choose a file format (TOML/YAML is an open
build-phase decision, doc 09 §12 item 1). It defines the *typed object* that the
rest of the platform depends on; :mod:`algroww.foundation.config.loader` turns a
parsed mapping into one of these.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from algroww.foundation.core.errors import ConfigurationError

#: Standard key under which the broker credential *reference* is expected in
#: ``secret_refs`` for paper/live runs. The value is a reference resolved by a
#: :class:`~algroww.foundation.config.secrets.SecretResolver`, never a plaintext
#: secret (doc 09 §5.4).
BROKER_SECRET_REF = "broker_credentials"


class RunMode(StrEnum):
    """The three run modes. Selected by configuration, realised by wiring."""

    BACKTEST = "backtest"
    PAPER = "paper"
    LIVE = "live"


@dataclass(frozen=True, slots=True)
class AlgrowwConfig:
    """The validated configuration handed to the composition root.

    Instances are immutable and self-validating: constructing one that violates a
    mode invariant raises :class:`ConfigurationError` immediately, so an invalid
    configuration can never reach a run (fail fast, doc 09 §4.2 step 1).
    """

    run_mode: RunMode
    environment: str
    random_seed: int | None = None
    simulation_start: datetime | None = None
    secret_refs: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Copy into an immutable mapping so the frozen guarantee is real.
        object.__setattr__(self, "secret_refs", MappingProxyType(dict(self.secret_refs)))
        self.validate()

    def validate(self) -> None:
        """Enforce cross-field invariants. Raises :class:`ConfigurationError`."""
        if not self.environment.strip():
            raise ConfigurationError("environment must be non-empty")

        for ref_key, ref_value in self.secret_refs.items():
            if not ref_value.strip():
                raise ConfigurationError(f"secret reference '{ref_key}' is empty")

        if self.run_mode is RunMode.BACKTEST:
            self._validate_backtest()
        else:
            self._validate_live_or_paper()

    def _validate_backtest(self) -> None:
        # Determinism is mandatory in research: a seeded start pins the timeline.
        if self.simulation_start is None:
            raise ConfigurationError("backtest requires simulation_start")
        if self.simulation_start.tzinfo is None:
            raise ConfigurationError("simulation_start must be timezone-aware")
        if self.random_seed is None:
            raise ConfigurationError("backtest requires random_seed for determinism")

    def _validate_live_or_paper(self) -> None:
        # Live/paper run on the wall clock; a simulation start would be a category
        # error, and broker credentials must be referenced.
        if self.simulation_start is not None:
            raise ConfigurationError(f"{self.run_mode.value} must not set simulation_start")
        if BROKER_SECRET_REF not in self.secret_refs:
            raise ConfigurationError(
                f"{self.run_mode.value} requires a '{BROKER_SECRET_REF}' secret reference"
            )
