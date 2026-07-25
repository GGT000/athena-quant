"""Configuration tests (doc 09 §5): validation fails fast, mode invariants hold,
loading is total, and secrets resolve by reference.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from algroww.foundation.config.loader import MappingConfigLoader, TomlConfigLoader
from algroww.foundation.config.models import (
    BROKER_SECRET_REF,
    AlgrowwConfig,
    RunMode,
)
from algroww.foundation.config.secrets import (
    EnvSecretResolver,
    MappingSecretResolver,
)
from algroww.foundation.core.errors import ConfigurationError

_START = datetime(2024, 1, 1, tzinfo=UTC)


def _valid_backtest() -> AlgrowwConfig:
    return AlgrowwConfig(
        run_mode=RunMode.BACKTEST,
        environment="dev",
        random_seed=42,
        simulation_start=_START,
    )


def test_valid_backtest_config_constructs() -> None:
    config = _valid_backtest()
    assert config.run_mode is RunMode.BACKTEST


def test_backtest_requires_simulation_start() -> None:
    with pytest.raises(ConfigurationError):
        AlgrowwConfig(run_mode=RunMode.BACKTEST, environment="dev", random_seed=1)


def test_backtest_requires_random_seed() -> None:
    with pytest.raises(ConfigurationError):
        AlgrowwConfig(
            run_mode=RunMode.BACKTEST, environment="dev", simulation_start=_START
        )


def test_backtest_rejects_naive_simulation_start() -> None:
    with pytest.raises(ConfigurationError):
        AlgrowwConfig(
            run_mode=RunMode.BACKTEST,
            environment="dev",
            random_seed=1,
            simulation_start=datetime(2024, 1, 1),  # noqa: DTZ001 — intentional
        )


def test_live_requires_broker_secret_reference() -> None:
    with pytest.raises(ConfigurationError):
        AlgrowwConfig(run_mode=RunMode.LIVE, environment="prod")


def test_live_rejects_simulation_start() -> None:
    with pytest.raises(ConfigurationError):
        AlgrowwConfig(
            run_mode=RunMode.LIVE,
            environment="prod",
            simulation_start=_START,
            secret_refs={BROKER_SECRET_REF: "UPSTOX_TOKEN"},
        )


def test_empty_environment_is_rejected() -> None:
    with pytest.raises(ConfigurationError):
        AlgrowwConfig(
            run_mode=RunMode.BACKTEST,
            environment="  ",
            random_seed=1,
            simulation_start=_START,
        )


def test_empty_secret_reference_is_rejected() -> None:
    with pytest.raises(ConfigurationError):
        AlgrowwConfig(
            run_mode=RunMode.LIVE,
            environment="prod",
            secret_refs={BROKER_SECRET_REF: "  "},
        )


def test_secret_refs_are_immutable() -> None:
    config = AlgrowwConfig(
        run_mode=RunMode.LIVE,
        environment="prod",
        secret_refs={BROKER_SECRET_REF: "UPSTOX_TOKEN"},
    )
    with pytest.raises(TypeError):
        config.secret_refs["injected"] = "x"  # type: ignore[index]


def test_mapping_loader_builds_backtest_from_iso_string() -> None:
    loader = MappingConfigLoader(
        {
            "run_mode": "backtest",
            "environment": "dev",
            "random_seed": 7,
            "simulation_start": "2024-01-01T00:00:00+00:00",
        }
    )
    config = loader.load()
    assert config.run_mode is RunMode.BACKTEST
    assert config.simulation_start == _START


def test_mapping_loader_rejects_unknown_mode() -> None:
    loader = MappingConfigLoader({"run_mode": "turbo", "environment": "dev"})
    with pytest.raises(ConfigurationError):
        loader.load()


def test_mapping_loader_rejects_bool_as_seed() -> None:
    loader = MappingConfigLoader(
        {
            "run_mode": "backtest",
            "environment": "dev",
            "random_seed": True,
            "simulation_start": "2024-01-01T00:00:00+00:00",
        }
    )
    with pytest.raises(ConfigurationError):
        loader.load()


def test_mapping_secret_resolver_resolves_and_rejects_missing() -> None:
    resolver = MappingSecretResolver({"UPSTOX_TOKEN": "abc123"})
    assert resolver.resolve("UPSTOX_TOKEN") == "abc123"
    with pytest.raises(ConfigurationError):
        resolver.resolve("MISSING")


def test_env_secret_resolver_reads_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UPSTOX_TOKEN", "xyz")
    assert EnvSecretResolver().resolve("UPSTOX_TOKEN") == "xyz"
    monkeypatch.delenv("UPSTOX_TOKEN", raising=False)
    with pytest.raises(ConfigurationError):
        EnvSecretResolver().resolve("UPSTOX_TOKEN")


def test_toml_loader_builds_backtest_with_native_datetime(tmp_path: Path) -> None:
    path = tmp_path / "algroww.toml"
    path.write_text(
        'run_mode = "backtest"\n'
        'environment = "dev"\n'
        "random_seed = 7\n"
        "simulation_start = 2024-01-01T00:00:00+00:00\n",
        encoding="utf-8",
    )
    config = TomlConfigLoader(path).load()
    assert config.run_mode is RunMode.BACKTEST
    assert config.simulation_start == _START


def test_toml_loader_parses_live_with_secret_refs_table(tmp_path: Path) -> None:
    path = tmp_path / "algroww.toml"
    path.write_text(
        'run_mode = "live"\n'
        'environment = "prod"\n'
        "\n"
        "[secret_refs]\n"
        f'{BROKER_SECRET_REF} = "UPSTOX_TOKEN"\n',
        encoding="utf-8",
    )
    config = TomlConfigLoader(path).load()
    assert config.run_mode is RunMode.LIVE
    assert config.secret_refs[BROKER_SECRET_REF] == "UPSTOX_TOKEN"


def test_toml_loader_missing_file_fails_fast(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        TomlConfigLoader(tmp_path / "does_not_exist.toml").load()


def test_toml_loader_rejects_malformed_toml(tmp_path: Path) -> None:
    path = tmp_path / "algroww.toml"
    path.write_text("run_mode = = broken", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        TomlConfigLoader(path).load()


def test_toml_loader_reuses_mapping_validation(tmp_path: Path) -> None:
    # An unknown run_mode must be rejected by the same validation the mapping
    # loader uses — the file adapter adds no parallel validation path.
    path = tmp_path / "algroww.toml"
    path.write_text('run_mode = "turbo"\nenvironment = "dev"\n', encoding="utf-8")
    with pytest.raises(ConfigurationError):
        TomlConfigLoader(path).load()
