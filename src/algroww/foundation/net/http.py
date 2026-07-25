"""The injectable HTTP-client seam every venue interaction passes through (ADR-0006).

Both the live broker transport (:mod:`algroww.execution.upstox_transport`) and the live
market-data feed (:mod:`algroww.data.upstox_data`) reach the outside world only through the
:class:`HttpClient` port defined here. Confining *all* network I/O to one narrow seam is
what makes those adapters unit-testable with **zero network**: a fake client returns canned
vendor responses, so the interesting logic above the seam — OAuth, JSON mapping, error
classification, point-in-time filtering — is exercised deterministically without a
credential or a socket (doc 01 §8; the same discipline that lets the Simulated Broker stand
in for a real one).

**Two deliberate shape decisions (ADR-0006).**

- *Status is data, not an exception.* :meth:`HttpClient.send` returns an
  :class:`HttpResponse` for **any** HTTP status code, including 4xx and 5xx. Only a
  *transport-level* failure — a connection that could not be made, a timeout, a DNS
  failure — raises :class:`HttpError`. Classifying a ``401`` as auth or a ``400`` as a
  rejection is the *adapter's* single responsibility (it knows the vendor's error
  semantics); the client must not pre-judge it by raising. This is why the stdlib client
  below catches ``urllib``'s raise-on-4xx/5xx behaviour and turns it back into a response.
- *Standard library only.* :class:`UrllibHttpClient` is built on ``urllib.request`` so the
  project keeps ``dependencies = []`` (ADR-0002). The port means a heavier client (a
  connection-pooling ``httpx``, say) can replace it later without touching a caller.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol
from urllib.parse import urlencode

from algroww.foundation.core.errors import AlgrowwError

#: Default per-request timeout for :class:`UrllibHttpClient`, in seconds. A live venue call
#: must not block a session's tick indefinitely; a timeout becomes an :class:`HttpError`,
#: which an adapter classifies as a fail-safe ``UNAVAILABLE`` broker failure (ADR-0005).
DEFAULT_TIMEOUT_SECONDS = 10.0

#: Default ``User-Agent`` for :class:`UrllibHttpClient`. ``urllib``'s stock agent
#: (``Python-urllib/3.x``) is blocked by Upstox's CDN — Cloudflare returns a ``403`` "Error
#: 1010: Access denied" on that signature, which would fail *every* live venue call before it
#: reached Upstox (verified against the live host, ADR-0006). An explicit, honest product
#: agent passes; the venue does not require a browser agent, so no user-agent spoofing is done.
DEFAULT_USER_AGENT = "algroww-quant/0.1.0"


class HttpError(AlgrowwError):
    """A transport-level HTTP failure: the request never produced a response.

    Raised for a connection failure, DNS failure, or timeout — *not* for an HTTP
    error status, which is returned as an :class:`HttpResponse` for the adapter to
    classify (ADR-0006). An adapter maps this to a fail-safe ``UNAVAILABLE`` outcome:
    the request's true fate is unknown, so the safe response is to halt and reconcile,
    never to blindly retry (doc 06 §7; ADR-0005).
    """


class HttpMethod(StrEnum):
    """The HTTP verbs the seam supports. An enum so a caller cannot typo a method."""

    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    PATCH = "PATCH"
    DELETE = "DELETE"


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """One HTTP request expressed in vendor-neutral terms.

    ``headers`` and ``query`` are copied into immutable mappings on construction so a
    frozen request cannot be mutated after the fact. ``query`` is URL-encoded and appended
    to ``url`` by the client, so a caller expresses parameters structurally rather than
    hand-building a query string. ``body`` is the raw request payload (already-encoded
    bytes, e.g. JSON) or ``None`` for a bodyless request.
    """

    method: HttpMethod
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    query: Mapping[str, str] = field(default_factory=dict)
    body: bytes | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", MappingProxyType(dict(self.headers)))
        object.__setattr__(self, "query", MappingProxyType(dict(self.query)))

    def full_url(self) -> str:
        """``url`` with any ``query`` parameters URL-encoded and appended."""
        if not self.query:
            return self.url
        separator = "&" if "?" in self.url else "?"
        return f"{self.url}{separator}{urlencode(dict(self.query))}"


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """The outcome of an HTTP request that produced a response — of any status.

    A ``4xx``/``5xx`` is a perfectly valid :class:`HttpResponse` here, not an error: the
    adapter inspects :attr:`status` (and, when present, the body) to classify the failure
    in its own vendor terms (ADR-0006). :meth:`json` decodes the body as JSON; a body that
    is not valid JSON raises, surfacing a malformed venue response loudly rather than
    silently returning nothing.
    """

    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", MappingProxyType(dict(self.headers)))

    @property
    def is_success(self) -> bool:
        """Whether the status is a 2xx success."""
        return 200 <= self.status < 300

    def text(self) -> str:
        """The response body decoded as UTF-8 text."""
        return self.body.decode("utf-8")

    def json(self) -> object:
        """The response body decoded as JSON.

        Typed as :class:`object` rather than ``Any`` so a caller must narrow the shape
        explicitly (with runtime checks) instead of trusting an unvalidated venue payload.
        """
        decoded: object = json.loads(self.body)
        return decoded


class HttpClient(Protocol):
    """The single seam every outbound HTTP call passes through (ADR-0006).

    A concrete implementation performs a real network request; a test double returns a
    canned :class:`HttpResponse`. Implementations must honour the contract that only a
    *transport-level* failure raises :class:`HttpError` — an HTTP error status is returned
    as a response for the adapter to classify.
    """

    def send(self, request: HttpRequest) -> HttpResponse: ...


class UrllibHttpClient:
    """A standard-library :class:`HttpClient` over ``urllib.request`` (ADR-0006).

    Zero third-party dependencies. It deliberately **does not raise on a 4xx/5xx**:
    ``urllib`` raises :class:`urllib.error.HTTPError` for those, but that exception *is* a
    response object (it carries the status, headers, and body), so this client catches it
    and returns a normal :class:`HttpResponse`, leaving classification to the adapter. A
    genuine transport failure (:class:`urllib.error.URLError` without a status, or a
    timeout) becomes an :class:`HttpError`.

    This is the operational binding; its behaviour against a real venue is only as verified
    as the surrounding integration testing allows (ADR-0006). Everything that consumes it is
    tested against a fake client, so no test here touches the network.
    """

    def __init__(self, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout

    def send(self, request: HttpRequest) -> HttpResponse:
        headers = dict(request.headers)
        # urllib's default User-Agent is blocked by Upstox's CDN (Cloudflare 1010), so set an
        # explicit product agent unless the caller already chose one (case-insensitive). This
        # is the difference between every live call 403-ing and reaching the venue (ADR-0006).
        if not any(name.lower() == "user-agent" for name in headers):
            headers["User-Agent"] = DEFAULT_USER_AGENT
        urllib_request = urllib.request.Request(
            url=request.full_url(),
            data=request.body,
            headers=headers,
            method=request.method.value,
        )
        try:
            with urllib.request.urlopen(urllib_request, timeout=self._timeout) as response:
                return HttpResponse(
                    status=int(response.status),
                    headers={key: value for key, value in response.headers.items()},
                    body=response.read(),
                )
        except urllib.error.HTTPError as http_error:
            # A 4xx/5xx: not a transport failure. Return it as a response so the adapter
            # classifies the status in its own vendor terms (ADR-0006).
            return HttpResponse(
                status=int(http_error.code),
                headers={key: value for key, value in http_error.headers.items()},
                body=http_error.read(),
            )
        except (urllib.error.URLError, TimeoutError, OSError) as transport_error:
            # The request never produced a response: connection refused, DNS failure,
            # timeout. A fail-safe UNAVAILABLE once an adapter translates it.
            raise HttpError(str(transport_error)) from transport_error
