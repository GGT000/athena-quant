"""Operational bootstrap — assemble a runnable Upstox paper/live session (doc 09 §4.2).

The composition root (:class:`~algroww.foundation.composition.CompositionRoot`) wires the
mode-agnostic object graph but is deliberately broker-agnostic: it takes a
:class:`~algroww.data.market_data.MarketDataPort` and a
:class:`~algroww.execution.broker.Broker` as *injected edges* and never names Upstox. This
module is the Upstox-specific outer layer that constructs those edges from resolved secrets
and hands them to the root, then wraps the resulting Live Runtime in a
:class:`~algroww.app.session.SessionRunner` so it can actually be driven on a schedule.

Keeping this here, in the application ring, preserves two invariants at once: the core stays
broker-neutral (Upstox appears only at this outermost seam), and paper-versus-live remains a
pure configuration choice — ``run_mode`` selects the mode, the same assembly builds either.

Paper versus live — the one real divergence (doc 06 §5.3, ADR-0005). Both modes observe the
*same* live Upstox market-data feed under a live clock; they differ only in what fills their
orders. A **paper** run wires a :class:`~algroww.execution.paper.PaperBroker` — the shared
simulated fill core pointed at the live feed — so it commits **no real capital** and places
**no order on the exchange**, while carrying the identical decide-on-close / fill-at-next-open
mechanics a backtest does. A **live** run wires the real
:class:`~algroww.execution.upstox.UpstoxBroker`, which places market orders on the venue. This
is the single place that distinction is made; everything above the broker port is identical.

Credential posture (doc 09 §5.4; ADR-0006). The day's Upstox access token is resolved from the
``broker_credentials`` secret reference through the injected
:class:`~algroww.foundation.config.secrets.SecretResolver`; it is never stored in the
repository or a config file. The v1 operator flow is the pre-obtained-token path: the operator
logs in out-of-band each morning and exports the day's token to the environment. The
authorization-code exchange lives at the transport layer for a future automated-login
bootstrap; v1 uses the token directly. For a live run, ``refresh_session`` is invoked here so
an absent token fails fast at assembly rather than mid-tick; a paper run has no order-placing
transport, so a bad token instead surfaces on the first live data read as a fail-safe error.

Network posture. Assembly performs *no* network I/O on the pre-obtained-token path
(``refresh_session`` short-circuits when a token is already present), so a bootstrapped
session is fully constructed before the first byte crosses the wire — every network
interaction is deferred to :meth:`SessionRunner.run`. This keeps the honesty constraint of
ADR-0006 intact: the concrete Upstox wire is exercised only when a real session runs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from algroww.app.session import (
    DailyAfterCloseSchedule,
    SessionRunner,
    SessionSchedule,
    Sleeper,
    WallClockSleeper,
)
from algroww.data.upstox_data import UpstoxMarketData
from algroww.domain.live import LiveRuntime, MultiStrategyLiveRuntime
from algroww.domain.portfolio import MultiStrategyPortfolioEngine, PortfolioEngine
from algroww.domain.risk import RiskEngine
from algroww.domain.strategy import Strategy
from algroww.execution.broker import Broker
from algroww.execution.paper import PaperBroker
from algroww.execution.upstox import UpstoxBroker
from algroww.execution.upstox_transport import UpstoxCredentials, UpstoxHttpTransport
from algroww.foundation.composition import Application, CompositionRoot
from algroww.foundation.config.loader import ConfigLoader
from algroww.foundation.config.models import BROKER_SECRET_REF, RunMode
from algroww.foundation.config.secrets import EnvSecretResolver, SecretResolver
from algroww.foundation.core.errors import ConfigurationError
from algroww.foundation.core.identifiers import StrategyId, Symbol
from algroww.foundation.monitoring.core import AlertChannel, KillSwitchSignal
from algroww.foundation.net.http import HttpClient, UrllibHttpClient

_UPSTOX_BASE_URL = "https://api.upstox.com/v2"


@dataclass(frozen=True, slots=True)
class UpstoxAppCredentials:
    """The non-secret Upstox application identity (doc 06 §5.2).

    These identify the registered Upstox *app*, not the day's session, so they are stable
    configuration rather than a rotating secret. The rotating credential — the day's access
    token — is resolved separately from the ``broker_credentials`` secret reference and is
    never carried here. ``api_secret`` is accepted for the authorization-code exchange path;
    it is unused on the pre-obtained-token path and can be a placeholder there.
    """

    api_key: str
    api_secret: str = ""
    redirect_uri: str = ""


@dataclass(frozen=True, slots=True)
class UpstoxLiveWiring:
    """Everything the bootstrap needs beyond config and secrets to build the session.

    Carries the research core to drive (a single ``strategy`` or a ``strategies`` mapping,
    the matching ``portfolio`` engine, the ``risk`` engine, and the ``universe`` that bounds
    the run) plus the Upstox-specific reference data (``instrument_keys`` mapping each
    :class:`Symbol` to its Upstox instrument key, and the app identity). Single- versus
    multi-strategy is decided here by which strategy field is supplied — exactly the wiring
    choice the composition root already enforces (supplying both is rejected).
    """

    instrument_keys: Mapping[Symbol, str]
    app_credentials: UpstoxAppCredentials
    portfolio: PortfolioEngine | MultiStrategyPortfolioEngine
    risk: RiskEngine
    universe: Sequence[Symbol]
    strategy: Strategy | None = None
    strategies: Mapping[StrategyId, Strategy] | None = None
    base_url: str = _UPSTOX_BASE_URL
    history_start: date | None = None
    """Optional lower bound on the candle history fetched from the venue.

    The live feed otherwise reaches back to its own default epoch, fetching many yearly windows
    per tick. A daily-rebalance run only needs enough trailing history to price the book and
    feed the strategy's longest lookback, so bounding this keeps a paper/live tick cheap. Left
    ``None`` the feed's default applies; it never affects correctness, only how many candle
    windows are requested."""


@dataclass(frozen=True, slots=True)
class UpstoxSession:
    """A fully-assembled, ready-to-run paper/live session.

    ``runner`` is the object the operator drives (:meth:`SessionRunner.run`); ``application``
    is the validated object graph behind it, exposed so the mode and the constructed driver
    can be inspected without running anything.
    """

    runner: SessionRunner
    application: Application


def _build_market_data(
    client: HttpClient, wiring: UpstoxLiveWiring, access_token: str
) -> UpstoxMarketData:
    # history_start is threaded only when supplied so the feed's own default remains the single
    # source of the default epoch; passing None here would override that default with a null.
    if wiring.history_start is None:
        return UpstoxMarketData(
            client,
            wiring.instrument_keys,
            access_token=access_token,
            base_url=wiring.base_url,
        )
    return UpstoxMarketData(
        client,
        wiring.instrument_keys,
        access_token=access_token,
        base_url=wiring.base_url,
        history_start=wiring.history_start,
    )


def build_upstox_session(
    *,
    loader: ConfigLoader,
    wiring: UpstoxLiveWiring,
    secret_resolver: SecretResolver | None = None,
    http_client: HttpClient | None = None,
    schedule: SessionSchedule | None = None,
    sleeper: Sleeper | None = None,
    alert_channel: AlertChannel | None = None,
    kill_switch: KillSwitchSignal | None = None,
) -> UpstoxSession:
    """Assemble the Upstox edges, wire them through the composition root, and return a runner.

    The single injection seam that keeps this testable without a network is ``http_client``:
    production defaults to the stdlib :class:`~algroww.foundation.net.http.UrllibHttpClient`,
    while a test supplies a fake. ``secret_resolver`` defaults to the environment resolver so
    the day's token is read from the process environment (doc 09 §5.4). ``schedule`` defaults
    to the daily-after-close NSE cadence; ``sleeper`` defaults to a real wall-clock wait
    against the application's clock.

    Raises :class:`ConfigurationError` if the configuration selects a backtest (this builds
    live edges — use the composition root directly for backtests), if the day's broker token
    cannot be resolved, or if the wired graph does not produce a Live Runtime.
    """
    config = loader.load()
    if config.run_mode is RunMode.BACKTEST:
        raise ConfigurationError(
            "build_upstox_session assembles paper/live edges; a backtest run must be built "
            "through CompositionRoot with simulated edges, not through this bootstrap"
        )

    resolver = secret_resolver if secret_resolver is not None else EnvSecretResolver()
    # Config validation already guarantees the broker reference is present for paper/live;
    # resolving it now turns an absent day-token into a fail-fast startup error (doc 09 §5.4).
    access_token = resolver.resolve(config.secret_refs[BROKER_SECRET_REF])

    client = http_client if http_client is not None else UrllibHttpClient()
    market_data = _build_market_data(client, wiring, access_token)

    # The broker is where paper and live genuinely diverge (doc 06 §5.3, ADR-0005). Both
    # observe the SAME live Upstox feed under a live clock; they differ only in what fills
    # their orders. PAPER wires a PaperBroker -- the shared simulated fill core pointed at the
    # live feed -- so a paper session commits NO real capital and places NO order on the
    # exchange, while carrying the identical decide-on-close / fill-at-next-open mechanics the
    # backtest does. LIVE wires the real UpstoxBroker, which places market orders on the venue.
    broker: Broker
    if config.run_mode is RunMode.LIVE:
        credentials = UpstoxCredentials(
            api_key=wiring.app_credentials.api_key,
            api_secret=wiring.app_credentials.api_secret,
            redirect_uri=wiring.app_credentials.redirect_uri,
            access_token=access_token,
        )
        transport = UpstoxHttpTransport(
            client,
            credentials,
            wiring.instrument_keys,
            base_url=wiring.base_url,
        )
        live_broker = UpstoxBroker(transport)
        # Pre-market OAuth step (doc 06 §5.2). On the pre-obtained-token path this validates
        # the token is present without a network call; an absent token is a fail-safe
        # BrokerAuthError rather than a silent proceed onto an unauthenticated session.
        live_broker.refresh_session()
        broker = live_broker
    else:  # RunMode.PAPER
        # No transport, no order-placing edge, no real capital: the paper broker simulates
        # fills locally against the live feed. A bad access token surfaces on the first live
        # data read as a fail-safe DataError, halting before any simulated trade.
        broker = PaperBroker(market_data)
    root = CompositionRoot(
        loader,
        secret_resolver=resolver,
        alert_channel=alert_channel,
        kill_switch=kill_switch,
        market_data=market_data,
        broker=broker,
        strategy=wiring.strategy,
        strategies=wiring.strategies,
        portfolio=wiring.portfolio,
        risk=wiring.risk,
        universe=wiring.universe,
    )
    application = root.build()

    driver = application.driver
    if not isinstance(driver, LiveRuntime | MultiStrategyLiveRuntime):
        # The composition root already validates wiring; this guard turns any future drift
        # (a backtest driver reaching here) into a loud failure instead of a silent misroute.
        raise ConfigurationError(
            f"expected a live runtime for a {config.run_mode.value} run, "
            f"got {type(driver).__name__}"
        )

    the_schedule = schedule if schedule is not None else DailyAfterCloseSchedule()
    the_sleeper = sleeper if sleeper is not None else WallClockSleeper(application.clock)
    runner = SessionRunner(
        session=driver,
        clock=application.clock,
        schedule=the_schedule,
        sleeper=the_sleeper,
        logger=application.logger,
        alert_channel=alert_channel,
    )
    return UpstoxSession(runner=runner, application=application)


__all__ = [
    "UpstoxAppCredentials",
    "UpstoxLiveWiring",
    "UpstoxSession",
    "build_upstox_session",
]
