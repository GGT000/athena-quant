"""Loading configuration into the typed :class:`AlgrowwConfig` (doc 09 §5).

Loading is split into two responsibilities so the on-disk *format* stays a thin,
replaceable edge (doc 09 §12 item 1): a format-specific step parses bytes into a
plain mapping, and :class:`MappingConfigLoader` turns that mapping into a
validated :class:`AlgrowwConfig`. :class:`TomlConfigLoader` is the chosen v1
file adapter — it reads a TOML file with the standard-library ``tomllib`` and
delegates all validation to :class:`MappingConfigLoader`, so no validation logic
is duplicated per format. Choosing TOML keeps configuration dependency-free,
strongly typed at the parser level, and consistent with ``pyproject.toml``.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Protocol

from algroww.foundation.config.models import AlgrowwConfig, RunMode
from algroww.foundation.core.errors import ConfigurationError


class ConfigLoader(Protocol):
    """Produces a validated :class:`AlgrowwConfig`.

    The composition root depends on this port, so where configuration comes from
    (a mapping, a file, an environment overlay) is a wiring choice, not something
    baked into startup.
    """

    def load(self) -> AlgrowwConfig: ...


class MappingConfigLoader:
    """Builds an :class:`AlgrowwConfig` from an already-parsed mapping.

    Raises :class:`ConfigurationError` on any shape/type problem, so malformed
    input fails at the edge before construction of the object graph begins.
    """

    def __init__(self, data: Mapping[str, object]) -> None:
        self._data = dict(data)

    def load(self) -> AlgrowwConfig:
        run_mode = self._parse_run_mode()
        environment = self._require_str("environment")
        random_seed = self._optional_int("random_seed")
        simulation_start = self._optional_datetime("simulation_start")
        secret_refs = self._parse_secret_refs()
        # AlgrowwConfig.__post_init__ enforces cross-field invariants.
        return AlgrowwConfig(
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


class TomlConfigLoader:
    """Loads an :class:`AlgrowwConfig` from a TOML file (doc 09 §5, §12 item 1).

    A thin edge adapter: it only turns a file into the mapping that
    :class:`MappingConfigLoader` already knows how to validate, so all shape and
    cross-field checks live in exactly one place. TOML is parsed by the standard
    library ``tomllib`` (no third-party dependency), and native TOML datetimes
    flow straight through to ``simulation_start``.

    Every failure surfaces as :class:`ConfigurationError` so a missing or
    malformed file fails at startup's edge rather than deep in the object graph.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    def load(self) -> AlgrowwConfig:
        try:
            raw = self._path.read_bytes()
        except OSError as exc:
            raise ConfigurationError(f"could not read config file '{self._path}': {exc}") from exc
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise ConfigurationError(
                f"config file '{self._path}' is not valid TOML: {exc}"
            ) from exc
        return MappingConfigLoader(data).load()
