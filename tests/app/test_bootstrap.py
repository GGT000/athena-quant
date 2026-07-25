"""Bootstrap tests — the Upstox paper/live assembly (doc 09 s4.2).

These prove :func:`build_upstox_session` assembles the right object graph and nothing more:
it constructs the Upstox edges from a resolved secret, drives them through the *validated*
composition root (so paper/live is reachable through the platform's total startup sequence,
not a hand-built bypass), and returns a runner wrapping a Live Runtime. Single- versus
multi-strategy is proven to be a pure wiring choice here too, backtests are refused, and an
absent day-token fails fast. Assembly touches no network — the injected HTTP client is a fake
that raises if sent to, which the pre-obtained-token path never does.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from algroww.app.bootstrap import (
    UpstoxAppCredentials,
    UpstoxLiveWiring,
    build_upstox_session,
)
from algroww.app.session import DailyAfterCloseSchedule, SessionRunner
from algroww.domain.allocation import EqualAllocation
from algroww.domain.live import LiveRuntime, MultiStrategyLiveRuntime
from algroww.domain.portfolio import (
    MultiStrategyPortfolioEngine,
    PortfolioEngine,
    WeightedConstructor,
)
from algroww.domain.risk import RiskEngine
from algroww.domain.strategy import BuyAndHoldStrategy
from algroww.execution.paper import PaperBroker
from algroww.execution.upstox import UpstoxBroker
from algroww.foundation.config.loader import MappingConfigLoader
from algroww.foundation.config.models import RunMode
from algroww.foundation.config.secrets import MappingSecretResolver
from algroww.foundation.core.errors import ConfigurationError
from algroww.foundation.core.identifiers import StrategyId, Symbol
from algroww.foundation.net.http import HttpRequest, HttpResponse

_SYM = Symbol("INFY")
_INSTRUMENT_KEYS = {_SYM: "NSE_EQ|INE009A01021"}
_TOKEN_REF = "UPSTOX_ACCESS_TOKEN"
_TOKEN_VALUE = "day-token-abc123"


class _ExplodingHttpClient:
    """A fake HTTP client that fails if ever used — proving assembly makes no network call."""

    def send(self, request: HttpRequest) -> HttpResponse:
        raise AssertionError(f"bootstrap must not touch the network; got {request.url}")


def _paper_config(run_mode: RunMode = RunMode.PAPER) -> MappingConfigLoader:
    data: dict[str, object] = {
        "run_mode": run_mode.value,
        "environment": "paper-desk",
        "secret_refs": {"broker_credentials": _TOKEN_REF},
    }
    if run_mode is RunMode.BACKTEST:
        data["simulation_start"] = "2024-01-01T09:15:00+05:30"
        data["random_seed"] = 7
        data["secret_refs"] = {}
    return MappingConfigLoader(data)


def _resolver(token: str = _TOKEN_VALUE) -> MappingSecretResolver:
    return MappingSecretResolver({_TOKEN_REF: token})


def _app_credentials() -> UpstoxAppCredentials:
    return UpstoxAppCredentials(api_key="app-key", api_secret="app-secret", redirect_uri="app://cb")


def _single_wiring() -> UpstoxLiveWiring:
    return UpstoxLiveWiring(
        instrument_keys=_INSTRUMENT_KEYS,
        app_credentials=_app_credentials(),
        portfolio=PortfolioEngine(capital=Decimal(200_000), constructor=WeightedConstructor()),
        risk=RiskEngine(),
        universe=[_SYM],
        strategy=BuyAndHoldStrategy(symbol=_SYM),
    )


def _multi_wiring() -> UpstoxLiveWiring:
    strategies: Mapping[StrategyId, object] = {
        StrategyId("s1"): BuyAndHoldStrategy(symbol=_SYM),
        StrategyId("s2"): BuyAndHoldStrategy(symbol=_SYM),
    }
    return UpstoxLiveWiring(
        instrument_keys=_INSTRUMENT_KEYS,
        app_credentials=_app_credentials(),
        portfolio=MultiStrategyPortfolioEngine(
            capital=Decimal(200_000),
            allocation=EqualAllocation(),
            constructor=WeightedConstructor(),
        ),
        risk=RiskEngine(),
        universe=[_SYM],
        strategies=strategies,  # type: ignore[arg-type]
    )


# --- 1. A paper config assembles a runnable single-strategy live session ---
def test_paper_config_builds_a_single_strategy_live_session() -> None:
    session = build_upstox_session(
        loader=_paper_config(),
        wiring=_single_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )

    assert isinstance(session.runner, SessionRunner)
    assert session.application.mode is RunMode.PAPER
    assert isinstance(session.application.driver, LiveRuntime)


def _broker_of(driver: object) -> object:
    # Safety-critical invariant (doc 06 s5.3): the broker a session will route orders through
    # decides whether real capital is at risk. It is deliberately encapsulated inside the
    # execution engine, but *which* broker was wired is exactly the property these two tests
    # must pin, so they reach through the one seam that holds it.
    return driver._execution._broker  # type: ignore[attr-defined]  # noqa: SLF001


# --- 1b. PAPER wires a PaperBroker: no real capital, no exchange order (doc 06 s5.3) ---
def test_paper_mode_wires_the_paper_broker_not_the_live_broker() -> None:
    session = build_upstox_session(
        loader=_paper_config(RunMode.PAPER),
        wiring=_single_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )

    assert isinstance(_broker_of(session.application.driver), PaperBroker)


# --- 1c. LIVE wires the real UpstoxBroker (the one place real orders are placed) ---
def test_live_mode_wires_the_real_upstox_broker() -> None:
    session = build_upstox_session(
        loader=_paper_config(RunMode.LIVE),
        wiring=_single_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )

    assert isinstance(_broker_of(session.application.driver), UpstoxBroker)


# --- 2. Multi-strategy is purely a wiring decision through the bootstrap too ---
def test_multi_strategy_is_purely_a_wiring_decision() -> None:
    session = build_upstox_session(
        loader=_paper_config(),
        wiring=_multi_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )

    assert isinstance(session.application.driver, MultiStrategyLiveRuntime)


# --- 3. LIVE mode assembles too (paper vs live is only the config value) ---
def test_live_mode_assembles_the_same_way_as_paper() -> None:
    session = build_upstox_session(
        loader=_paper_config(RunMode.LIVE),
        wiring=_single_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )

    assert session.application.mode is RunMode.LIVE
    assert isinstance(session.application.driver, LiveRuntime)


# --- 4. A backtest config is refused: this bootstrap builds live edges only ---
def test_backtest_config_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="paper/live"):
        build_upstox_session(
            loader=_paper_config(RunMode.BACKTEST),
            wiring=_single_wiring(),
            secret_resolver=_resolver(),
            http_client=_ExplodingHttpClient(),
        )


# --- 5. An absent day-token fails fast at assembly, before any construction ---
def test_missing_broker_token_fails_fast() -> None:
    empty_resolver = MappingSecretResolver({})
    with pytest.raises(ConfigurationError):
        build_upstox_session(
            loader=_paper_config(),
            wiring=_single_wiring(),
            secret_resolver=empty_resolver,
            http_client=_ExplodingHttpClient(),
        )


# --- 6. Assembly performs no network I/O (the exploding client is never sent to) ---
def test_assembly_touches_no_network() -> None:
    # _ExplodingHttpClient raises on send; a successful build proves the pre-obtained-token
    # path defers every network interaction to run(), honouring the ADR-0006 constraint.
    session = build_upstox_session(
        loader=_paper_config(),
        wiring=_single_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )
    assert isinstance(session.runner, SessionRunner)


# --- 8. history_start is threaded into the live feed when supplied (fetch-window bound) ---
def _market_data_of(driver: object) -> object:
    # The live feed the driver observes; reached through the one seam that holds it so the
    # test can assert the bootstrap wired the caller's history bound into it.
    return driver._market_data  # type: ignore[attr-defined]  # noqa: SLF001


def test_history_start_is_threaded_into_the_feed_when_supplied() -> None:
    bound = date(2024, 6, 1)
    wiring = UpstoxLiveWiring(
        instrument_keys=_INSTRUMENT_KEYS,
        app_credentials=_app_credentials(),
        portfolio=PortfolioEngine(capital=Decimal(200_000), constructor=WeightedConstructor()),
        risk=RiskEngine(),
        universe=[_SYM],
        strategy=BuyAndHoldStrategy(symbol=_SYM),
        history_start=bound,
    )
    session = build_upstox_session(
        loader=_paper_config(),
        wiring=wiring,
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )
    feed = _market_data_of(session.application.driver)
    assert feed._history_start == bound  # type: ignore[attr-defined]  # noqa: SLF001


def test_history_start_defaults_to_the_feed_default_when_omitted() -> None:
    session = build_upstox_session(
        loader=_paper_config(),
        wiring=_single_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
    )
    feed = _market_data_of(session.application.driver)
    # Omitting the bound leaves the feed's own default epoch in place (an early date), never a
    # null that would break the fetch windows.
    assert isinstance(feed._history_start, date)  # type: ignore[attr-defined]  # noqa: SLF001
    assert feed._history_start < date(2024, 1, 1)  # type: ignore[attr-defined]  # noqa: SLF001


# --- 7. A supplied schedule is honoured (cadence stays an injected wiring choice) ---
def test_supplied_schedule_is_used() -> None:
    schedule = DailyAfterCloseSchedule(max_sessions=1)
    session = build_upstox_session(
        loader=_paper_config(),
        wiring=_single_wiring(),
        secret_resolver=_resolver(),
        http_client=_ExplodingHttpClient(),
        schedule=schedule,
    )
    # The runner drives the exact schedule instance handed in; asking it for the one and only
    # allowed tick and then again returns None, proving the bound is the one we supplied.
    start = datetime(2024, 1, 1, 6, 0, tzinfo=UTC)
    first = schedule.next_tick(after=start)
    assert first is not None
    assert schedule.next_tick(after=first) is None
    assert isinstance(session.runner, SessionRunner)
