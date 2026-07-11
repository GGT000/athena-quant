"""Loading configuration into the typed :class:`AthenaConfig` (doc 09 §5).

The *format* of on-disk configuration (TOML/YAML/env overlays) is a deferred
build-phase decision (doc 09 §12 item 1). To keep that decision open without
blocking Phase 0, loading is split: a format-specific step parses bytes into a
plain mapping, and :class:`MappingConfigLoader` turns that mapping into a
validated :class:`AthenaConfig`. When a file format is chosen, it becomes a thin
adapter that produces the mapping this loader already consumes.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol

from athena.foundation.config.models import AthenaConfig, RunMode
from athena.foundation.core.errors import ConfigurationError


class ConfigLoader(Protocol):
    """Produces a validated :class:`AthenaConfig`.

    The composition root depends on this port, so where configuration comes from
    (a mapping, a file, an environment overlay) is a wiring choice, not something
    baked into startup.
    """

    def load(self) -> AthenaConfig: ...


class MappingConfigLoader:
    """Builds an :class:`AthenaConfig` from an already-parsed mapping.

    Raises :class:`ConfigurationError` on any shape/type problem, so malformed
    input fails at the edge before construction of the object graph begins.
    """

    def __init__(self, data: Mapping[str, object]) -> None:
        self._data = dict(data)

    def load(self) -> AthenaConfig:
        run_mode = self._parse_run_mode()
        environment = self._require_str("environment")
        random_seed = self._optional_int("random_seed")
        simulation_start = self._optional_datetime("simulation_start")
        secret_refs = self._parse_secret_refs()
        # AthenaConfig.__post_init__ enforces cross-field invariants.
        return AthenaConfig(
            run_mode=run_mode,
            environment=environment,
            random_seed=random_seed,
            simulation_start=simulation_start,
            secret_refs=secret_refs,
        )

    def _parse_run_mode(self) -> RunMode:
        raw = self._data.get("run_mode")
        if not isinstance(raw, str):
            raise ConfigurationError("run_mode is required and must be a string")
        try:
            return RunMode(raw)
        except ValueError:
            valid = ", ".join(mode.value for mode in RunMode)
            raise ConfigurationError(
                f"run_mode '{raw}' is invalid; expected one of: {valid}"
            ) from None

    def _require_str(self, key: str) -> str:
        raw = self._data.get(key)
        if not isinstance(raw, str):
            raise ConfigurationError(f"{key} is required and must be a string")
        return raw

    def _optional_int(self, key: str) -> int | None:
        raw = self._data.get(key)
        if raw is None:
            return None
        # bool is a subclass of int; reject it to avoid silent truthiness bugs.
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ConfigurationError(f"{key} must be an integer")
        return raw

    def _optional_datetime(self, key: str) -> datetime | None:
        raw = self._data.get(key)
        if raw is None:
            return None
        if isinstance(raw, datetime):
            return raw
        if isinstance(raw, str):
            try:
                return datetime.fromisoformat(raw)
            except ValueError:
                raise ConfigurationError(f"{key} must be an ISO-8601 datetime string") from None
        raise ConfigurationError(f"{key} must be a datetime or ISO-8601 string")

    def _parse_secret_refs(self) -> Mapping[str, str]:
        raw = self._data.get("secret_refs", {})
        if not isinstance(raw, Mapping):
            raise ConfigurationError("secret_refs must be a mapping of name to reference")
        refs: dict[str, str] = {}
        for key, value in raw.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise ConfigurationError("secret_refs keys and values must be strings")
            refs[key] = value
        return refs
