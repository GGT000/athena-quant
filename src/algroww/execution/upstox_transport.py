"""The concrete Upstox transport: the venue wire behind the broker adapter (ADR-0006).

:class:`~algroww.execution.upstox.UpstoxBroker` (Slice G) holds all *broker logic* over an
injected :class:`~algroww.execution.upstox.UpstoxTransport` seam; this module is the concrete
implementation of that seam — the real HTTP + OAuth binding to Upstox's REST API. It is the
one place that knows Upstox request/response JSON, endpoint paths, and error semantics, and
it reaches the network only through the injected :class:`~algroww.foundation.net.http.HttpClient`
port, so every mapping and classification path here is unit-tested with a **fake client and
zero network** (ADR-0006).

**Unverified-against-live-API (honest disclosure, ADR-0006).** The exact endpoint paths and
JSON field names below follow Upstox's published v2 API, but they have **not** been exercised
against the live venue or a sandbox from here (no credential, no network). They are therefore
the single deferred surface of Phase 4.5: isolated to this module, covered by fakes that
assert the *shape* of the mapping, and flagged for verification against Upstox v2 before any
real-money session. A correction to a field name or path touches nothing above this transport.

**Instrument identity is injected, not resolved.** Upstox addresses instruments by an
*instrument key* (e.g. ``NSE_EQ|INE002A01018``), while the neutral contract speaks in
:class:`~algroww.foundation.core.identifiers.Symbol`. Symbol -> instrument-key resolution is a
Data-Engine concern (doc 02 instrument master, deferred), so it is supplied here as an
injected mapping rather than fetched. Venue responses that carry a ``trading_symbol`` are read
back into a :class:`Symbol` directly.

**Error translation (doc 06 §5.2; ADR-0006).** A transport-level failure from the HTTP seam
(:class:`~algroww.foundation.net.http.HttpError`) is a fail-safe ``UNAVAILABLE``. An HTTP error
*status* is classified here — ``401``/``403`` -> ``AUTH``, ``400``/``422`` -> ``REJECTED``,
everything else non-2xx (``404``/``408``/``409``/``429``/``5xx``) -> ``UNAVAILABLE`` — into a
:class:`~algroww.execution.upstox.TransportError` tagged with a neutral
:class:`~algroww.execution.upstox.TransportFailure`, which the adapter above maps onto Algroww's
broker error taxonomy. A malformed but 2xx response is an unclassified ``TransportError``
(fail-safe, still a halt).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from algroww.execution.broker import Fill, Order
from algroww.execution.primitives import OrderSide
from algroww.execution.upstox import TransportError, TransportFailure, VenueFill
from algroww.foundation.core.identifiers import Symbol
from algroww.foundation.net.http import (
    HttpClient,
    HttpError,
    HttpMethod,
    HttpRequest,
    HttpResponse,
)

#: The Upstox v2 API root. Configurable so a sandbox base can be substituted without a code
#: change; the default targets the production host.
DEFAULT_BASE_URL = "https://api.upstox.com/v2"

# Upstox v2 endpoint paths (relative to the base URL). Grouped here so the unverified
# surface (ADR-0006) is legible in one place.
_TOKEN_PATH = "/login/authorization/token"
_PLACE_ORDER_PATH = "/order/place"
_TRADES_PATH = "/order/trades/get-trades-for-day"
_POSITIONS_PATH = "/portfolio/short-term-positions"

# The Upstox product code for compulsory-delivery equity settlement (doc 03 §8, v1 segment).
_DELIVERY_PRODUCT = "D"

#: NSE trades report an ``exchange_timestamp`` as an IST wall-clock string; a naive value is
#: anchored to this zone so a fill time is unambiguous across machines.
_IST = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True, slots=True)
class UpstoxCredentials:
    """The OAuth material an Upstox session needs (doc 06 §5.2; doc 09 §5.4).

    Resolved from secret *references* at the composition boundary, never stored in the
    repository. Upstox's v2 flow is a daily browser login that yields a short-lived
    ``authorization_code``, which the app exchanges for an ``access_token`` valid until the
    next pre-market cutoff. Two supply paths are supported so both the operational reality
    and the exchange are testable:

    - a pre-obtained ``access_token`` (the common case: the operator logs in out-of-band and
      provides the day's token), used directly as the bearer credential; or
    - an ``authorization_code`` plus ``api_key``/``api_secret``/``redirect_uri``, which
      :meth:`UpstoxHttpTransport.refresh_token` exchanges for an access token.
    """

    api_key: str
    api_secret: str
    redirect_uri: str
    access_token: str | None = None
    authorization_code: str | None = None

    def __post_init__(self) -> None:
        # The pre-obtained-token path (access_token set, no code) needs no client secret. But
        # the code-exchange path posts api_key/api_secret/redirect_uri to the token endpoint,
        # and an empty client secret would silently 401 at the venue. Fail fast at construction
        # so a default-constructed credentials object can never reach the exchange half-formed.
        if self.authorization_code is not None:
            missing = [
                name
                for name, value in (
                    ("api_key", self.api_key),
                    ("api_secret", self.api_secret),
                    ("redirect_uri", self.redirect_uri),
                )
                if not value
            ]
            if missing:
                raise TransportError(
                    TransportFailure.AUTH,
                    f"authorization-code exchange requires {', '.join(missing)}",
                )


class UpstoxHttpTransport:
    """A concrete :class:`~algroww.execution.upstox.UpstoxTransport` over the HTTP seam.

    Performs Upstox's real REST calls through the injected
    :class:`~algroww.foundation.net.http.HttpClient`, holds the current access token, and
    translates venue failures into the neutral transport taxonomy. It contains no broker
    logic (that lives in :class:`~algroww.execution.upstox.UpstoxBroker`) — only request
    construction, response parsing, and error classification.
    """

    def __init__(
        self,
        http_client: HttpClient,
        credentials: UpstoxCredentials,
        instrument_keys: Mapping[Symbol, str],
        *,
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        self._http = http_client
        self._credentials = credentials
        self._instrument_keys = dict(instrument_keys)
        # Reverse map for reading venue responses that key by instrument token.
        self._symbol_by_key = {key: symbol for symbol, key in self._instrument_keys.items()}
        self._base_url = base_url.rstrip("/")
        self._access_token = credentials.access_token

    # --- UpstoxTransport ---------------------------------------------------
    def refresh_token(self) -> None:
        """Obtain a fresh access token, or confirm a pre-provided one exists.

        With an ``authorization_code`` and client credentials, exchanges them at the token
        endpoint and stores the resulting access token. Without a code, a pre-provided
        ``access_token`` is accepted as-is; its absence is a fail-safe ``AUTH`` failure
        rather than a silent proceed onto an unauthenticated session (doc 06 §5.2).
        """
        if self._credentials.authorization_code is None:
            if self._access_token is None:
                raise TransportError(
                    TransportFailure.AUTH,
                    "no access token and no authorization code to exchange",
                )
            return
        body = {
            "code": self._credentials.authorization_code,
            "client_id": self._credentials.api_key,
            "client_secret": self._credentials.api_secret,
            "redirect_uri": self._credentials.redirect_uri,
            "grant_type": "authorization_code",
        }
        payload = self._request(
            HttpMethod.POST, _TOKEN_PATH, form_body=body, authenticated=False
        )
        token = _string_field(payload, "access_token")
        self._access_token = token

    @property
    def access_token(self) -> str | None:
        """The current access token, or ``None`` before one is provided or exchanged.

        Read-only: a token is set at construction (a pre-obtained token) or by
        :meth:`refresh_token` (a code exchange). Exposed so the token-automation layer
        (:mod:`algroww.execution.upstox_auth`) can read the freshly exchanged token to cache
        it, without reaching into private state.
        """
        return self._access_token

    def place_order(self, order: Order, submitted_at: datetime, *, is_amo: bool = False) -> str:
        """Place a plain market order that realises the target and return its venue id.

        The v1 order type is a market order (ADR-0005); ``submitted_at`` is accepted for the
        contract's sake but Upstox timestamps the order itself. An unknown instrument (no
        injected key) is a ``REJECTED`` failure — the order cannot be addressed to the venue.

        ``is_amo`` marks the order as an after-market order: placed outside trading hours it is
        queued by the venue and submitted at the next session's open, rather than rejected for
        being off-hours. It defaults to ``False`` so the normal in-session live path is
        unchanged; only an explicit off-hours placement (e.g. a verification run) sets it.
        """
        instrument_key = self._instrument_keys.get(order.symbol)
        if instrument_key is None:
            raise TransportError(
                TransportFailure.REJECTED,
                f"no Upstox instrument key configured for {order.symbol.value}",
            )
        body = {
            "quantity": order.quantity,
            "product": _DELIVERY_PRODUCT,
            "validity": "DAY",
            "price": 0,
            "instrument_token": instrument_key,
            "order_type": "MARKET",
            "transaction_type": "BUY" if order.side is OrderSide.BUY else "SELL",
            "disclosed_quantity": 0,
            "trigger_price": 0,
            "is_amo": is_amo,
        }
        payload = self._request(HttpMethod.POST, _PLACE_ORDER_PATH, json_body=body)
        data = _mapping_field(payload, "data")
        return _string_field(data, "order_id")

    def poll_fills(self, as_of: datetime) -> Sequence[VenueFill]:
        """Return the venue's trades for the day as neutral :class:`VenueFill`s (cumulative).

        The adapter above de-duplicates by order id, so reporting the full day's trades on
        every poll is correct — mirroring how a venue reports growing state, not a delta.
        """
        payload = self._request(HttpMethod.GET, _TRADES_PATH)
        trades = _sequence_field(payload, "data")
        fills: list[VenueFill] = []
        for entry in trades:
            trade = _as_mapping(entry, "trade")
            fills.append(self._venue_fill(trade, as_of))
        return tuple(fills)

    def positions(self) -> Mapping[Symbol, int]:
        """Return the venue's net position book (doc 06 §6), skipping flat holdings."""
        payload = self._request(HttpMethod.GET, _POSITIONS_PATH)
        rows = _sequence_field(payload, "data")
        book: dict[Symbol, int] = {}
        for entry in rows:
            row = _as_mapping(entry, "position")
            quantity = _int_field(row, "quantity")
            if quantity == 0:
                continue
            book[self._resolve_symbol(row)] = quantity
        return book

    # --- Request/response plumbing ----------------------------------------
    def _venue_fill(self, trade: Mapping[str, object], as_of: datetime) -> VenueFill:
        order_id = _string_field(trade, "order_id")
        side = _order_side(_string_field(trade, "transaction_type"))
        quantity = _int_field(trade, "quantity")
        price = _decimal_field(trade, "average_price")
        fill = Fill(
            symbol=self._resolve_symbol(trade),
            side=side,
            quantity=quantity,
            price=price,
            fill_time=_fill_time(trade, as_of),
        )
        return VenueFill(order_id=order_id, fill=fill)

    def _resolve_symbol(self, row: Mapping[str, object]) -> Symbol:
        # Prefer the instrument token (reverse-mapped through the injected keys); fall back
        # to the trading symbol the venue reports. Upstox names this field ``tradingsymbol``
        # (one word) on trade and position rows (verified against the Upstox v2 SDK models).
        # One of the two must be present.
        token = row.get("instrument_token")
        if isinstance(token, str) and token in self._symbol_by_key:
            return self._symbol_by_key[token]
        trading_symbol = row.get("tradingsymbol")
        if isinstance(trading_symbol, str) and trading_symbol.strip():
            return Symbol(value=trading_symbol)
        raise TransportError(None, "venue row has no resolvable instrument identity")

    def _request(
        self,
        method: HttpMethod,
        path: str,
        *,
        json_body: Mapping[str, object] | None = None,
        form_body: Mapping[str, object] | None = None,
        authenticated: bool = True,
    ) -> object:
        headers = {"Accept": "application/json"}
        if authenticated:
            if self._access_token is None:
                raise TransportError(TransportFailure.AUTH, "no access token; refresh first")
            headers["Authorization"] = f"Bearer {self._access_token}"
        body: bytes | None = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(dict(json_body)).encode("utf-8")
        elif form_body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = _urlencode_form(form_body).encode("utf-8")
        request = HttpRequest(
            method=method, url=f"{self._base_url}{path}", headers=headers, body=body
        )
        try:
            response = self._http.send(request)
        except HttpError as exc:
            # The request never produced a response: unknown state, fail safe.
            raise TransportError(TransportFailure.UNAVAILABLE, str(exc)) from exc
        if not response.is_success:
            raise _classify_status(response)
        return _parse_json(response)


# --- Module-level parsing/classification helpers --------------------------
# Kept free of transport state so they are trivially testable and reusable across the
# request paths. Each raises a fail-safe TransportError on a malformed venue payload.


def _classify_status(response: HttpResponse) -> TransportError:
    """Map an HTTP error status onto the neutral transport taxonomy (ADR-0006)."""
    message = _error_message(response)
    if response.status in (401, 403):
        return TransportError(TransportFailure.AUTH, message)
    if response.status in (400, 422):
        return TransportError(TransportFailure.REJECTED, message)
    # 404/408/409/429/5xx and any other non-2xx: state is unknown or transient -> fail safe.
    return TransportError(TransportFailure.UNAVAILABLE, message)


def _error_message(response: HttpResponse) -> str:
    # Best-effort extraction of a human-readable message; never itself a failure path. Upstox
    # returns a structured error envelope -- {"status":"error","errors":[{"errorCode":..,
    # "message":..}]} -- so a bare top-level string is not enough: the actionable detail
    # (e.g. UDAPI... codes) lives inside the ``errors`` list. A non-JSON body (a CDN/HTML
    # block) falls back to a trimmed raw-text snippet so the reason is never fully swallowed.
    try:
        payload = response.json()
    except json.JSONDecodeError:
        return _raw_text_message(response)
    if isinstance(payload, Mapping):
        nested = _nested_error_detail(payload.get("errors"))
        if nested:
            return f"HTTP {response.status}: {nested}"
        for key in ("message", "error"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return f"HTTP {response.status}: {value}"
    return _raw_text_message(response)


def _nested_error_detail(errors: object) -> str:
    # Upstox's ``errors`` is a list of objects, each carrying an ``errorCode`` and ``message``.
    # Join them into one "CODE: message" string so every code the venue reported is surfaced.
    if not isinstance(errors, Sequence) or isinstance(errors, str):
        return ""
    parts: list[str] = []
    for item in errors:
        if not isinstance(item, Mapping):
            continue
        code = item.get("errorCode") or item.get("error_code")
        message = item.get("message")
        code_str = str(code).strip() if isinstance(code, str) and code.strip() else ""
        msg_str = str(message).strip() if isinstance(message, str) and message.strip() else ""
        if code_str and msg_str:
            parts.append(f"{code_str}: {msg_str}")
        elif msg_str:
            parts.append(msg_str)
        elif code_str:
            parts.append(code_str)
    return "; ".join(parts)


def _raw_text_message(response: HttpResponse) -> str:
    # Last resort: a trimmed snippet of the raw body so a non-JSON error (e.g. an HTML CDN
    # block) still shows *something* actionable rather than a bare status code.
    try:
        text = response.text().strip()
    except (UnicodeDecodeError, ValueError):
        return f"HTTP {response.status}"
    if not text:
        return f"HTTP {response.status}"
    snippet = " ".join(text.split())
    if len(snippet) > 300:
        snippet = snippet[:300] + "..."
    return f"HTTP {response.status}: {snippet}"


def _parse_json(response: HttpResponse) -> object:
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise TransportError(None, f"malformed JSON from venue: {exc}") from exc


def _as_mapping(value: object, what: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TransportError(None, f"expected a JSON object for {what}")
    return value


def _mapping_field(payload: object, key: str) -> Mapping[str, object]:
    mapping = _as_mapping(payload, "response")
    value = mapping.get(key)
    if not isinstance(value, Mapping):
        raise TransportError(None, f"missing or malformed '{key}' object in response")
    return value


def _sequence_field(payload: object, key: str) -> Sequence[object]:
    mapping = _as_mapping(payload, "response")
    value = mapping.get(key)
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise TransportError(None, f"missing or malformed '{key}' list in response")
    return value


def _string_field(payload: object, key: str) -> str:
    mapping = _as_mapping(payload, "object")
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise TransportError(None, f"missing or empty '{key}' in response")
    return value


def _int_field(mapping: Mapping[str, object], key: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TransportError(None, f"missing or non-integer '{key}' in response")
    return value


def _decimal_field(mapping: Mapping[str, object], key: str) -> Decimal:
    value = mapping.get(key)
    if not isinstance(value, int | float | str) or isinstance(value, bool):
        raise TransportError(None, f"missing or non-numeric '{key}' in response")
    try:
        # str() first so a float is read via its shortest round-trippable repr, not its
        # binary expansion, keeping fill prices reproducible (doc 02 money-as-Decimal).
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise TransportError(None, f"un-parseable decimal for '{key}': {value!r}") from exc


def _order_side(transaction_type: str) -> OrderSide:
    normalised = transaction_type.strip().upper()
    if normalised == "BUY":
        return OrderSide.BUY
    if normalised == "SELL":
        return OrderSide.SELL
    raise TransportError(None, f"unrecognised transaction type {transaction_type!r}")


def _fill_time(trade: Mapping[str, object], as_of: datetime) -> datetime:
    # Upstox v2 reports a trade's exchange_timestamp as an IST wall-clock string
    # (e.g. "2024-03-01 14:30:00"); some venue endpoints have historically used epoch
    # milliseconds. Accept both, and when the value is absent or unparseable fall back to the
    # poll instant so a fill always carries a time. The exact live string format is unverified
    # against the venue (ADR-0006); the ISO/epoch parse is defensive, never fabricating a time.
    raw = trade.get("exchange_timestamp")
    if isinstance(raw, bool):
        return as_of
    if isinstance(raw, int):
        return datetime.fromtimestamp(raw / 1000, tz=UTC)
    if isinstance(raw, str) and raw.strip():
        return _parse_exchange_timestamp(raw.strip(), as_of)
    return as_of


def _parse_exchange_timestamp(raw: str, as_of: datetime) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return as_of
    # A naive venue timestamp is IST wall-clock; anchor it so the fill time is unambiguous.
    return parsed.replace(tzinfo=_IST) if parsed.tzinfo is None else parsed


def _urlencode_form(form: Mapping[str, object]) -> str:
    return urlencode({key: _form_value(value) for key, value in form.items()})


def _form_value(value: object) -> str:
    # Normalise the wire form so future non-string payloads encode the way an HTTP form
    # expects, not the way Python's str() happens to render them. str(True) is "True"
    # (Python-cased), which a venue reading a form body would not recognise; JSON-style
    # "true"/"false" is the safe encoding. Ints serialise as their decimal form.
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(int(value))
    return str(value)
