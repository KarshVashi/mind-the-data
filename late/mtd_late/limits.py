"""Rate limits and a cap on database work for the web service (D82).

Three layers, from the outside in:

1. **Per client**: a token bucket per client address, for every path that can
   reach the database. Over it, 429 with Retry-After.
2. **For everyone**: a global token bucket, and a cap on requests that may
   reach the database at once. Neither depends on knowing who the client is,
   so a forged address header cannot get past them. Over either, 503 with
   Retry-After.
3. **Database slots**: every read takes one of a few slots before it opens a
   connection (web.Database), with a bounded wait. Tool code reading the
   store takes the same slots as the routes.

Addresses are never stored or logged. Each is hashed with a key that is
random per process, the hashes live only in memory, in a table with a hard
size bound, and an entry goes once its bucket would be full again.
"""

import hashlib
import ipaddress
import json
import logging
import math
import os
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

Scope = dict[str, Any]
Message = dict[str, Any]
Receive = Callable[[], Any]
Send = Callable[[Message], Any]
ASGIApp = Callable[[Scope, Receive, Send], Any]
Clock = Callable[[], float]

TOO_MANY = "You have asked a lot of questions in a short time. Wait a minute, then try again."
BUSY = "The checker is busy just now. Try again in a few seconds."
# Seconds a client is asked to wait when the service, not the client, is at its
# limit: a full set of slots clears in a few seconds.
BUSY_SECONDS = 5
# How a client's address is found, in order. See D82 for which a client can forge.
DEFAULT_ADDRESS_HEADERS = ("cf-connecting-ip", "true-client-ip", "x-forwarded-for")
PEER = "peer"

log = logging.getLogger(__name__)


class Busy(Exception):
    """Every database slot stayed taken for the whole wait."""


@dataclass(frozen=True)
class Cost:
    """What one request of a kind costs. The /mcp mount can be given its own."""

    name: str
    tokens: float = 1.0
    reads_database: bool = True
    html: bool = False


FREE = Cost("free", tokens=0, reads_database=False)
PAGE = Cost("page", html=True)
API = Cost("api")
# The most any kind of request costs: a burst must hold at least this much.
MOST_TOKENS = 1.0


@dataclass(frozen=True)
class Settings:
    """The limits, each from an environment variable (docs/runbook.md)."""

    enabled: bool = True
    client_burst: float = 30
    client_per_minute: float = 12
    global_burst: float = 60
    global_per_second: float = 5
    in_flight: int = 16
    db_slots: int = 4
    db_wait_seconds: float = 3
    clients: int = 10_000
    address_headers: tuple[str, ...] = DEFAULT_ADDRESS_HEADERS

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        """The settings, with the default for any value that is missing or not allowed.

        A mistyped value must not stop the service starting, or turn a limit
        into a lock-out: a burst below 1 could never pay for one request and a
        rate of 0 never refills. So a bad value is logged by name and the
        default is used; LATE_LIMITS=0 is the only way to switch limits off.
        """
        env = os.environ if environ is None else environ
        base = cls()

        def number(name: str, default: float, *, least: float = 0, above: bool = False) -> float:
            text = env.get(name, "").strip()
            if not text:
                return default
            try:
                value = float(text)
            except ValueError:
                value = math.nan
            if math.isfinite(value) and (value > least if above else value >= least):
                return value
            log.warning(json.dumps({"event": "bad_setting", "setting": name, "used": default}))
            return default

        headers = tuple(
            h.strip().lower() for h in env.get("LATE_CLIENT_ADDRESS_HEADERS", "").split(",")
        )
        switch = env.get("LATE_LIMITS", "").strip().lower()
        return cls(
            enabled=switch not in {"0", "off", "false", "no"},
            client_burst=number("LATE_LIMIT_CLIENT_BURST", base.client_burst, least=MOST_TOKENS),
            client_per_minute=number(
                "LATE_LIMIT_CLIENT_PER_MINUTE", base.client_per_minute, above=True
            ),
            global_burst=number("LATE_LIMIT_GLOBAL_BURST", base.global_burst, least=MOST_TOKENS),
            global_per_second=number(
                "LATE_LIMIT_GLOBAL_PER_SECOND", base.global_per_second, above=True
            ),
            in_flight=int(number("LATE_LIMIT_IN_FLIGHT", base.in_flight, least=1)),
            db_slots=int(number("LATE_DB_SLOTS", base.db_slots, least=1)),
            db_wait_seconds=number("LATE_DB_WAIT_SECONDS", base.db_wait_seconds),
            clients=int(number("LATE_LIMIT_CLIENTS", base.clients, least=1)),
            address_headers=tuple(h for h in headers if h) or base.address_headers,
        )


@dataclass
class _Bucket:
    tokens: float
    at: float


class TokenBucket:
    """One bucket: holds up to `burst` tokens and gains `per_second` of them a second."""

    def __init__(self, burst: float, per_second: float, *, clock: Clock = time.monotonic) -> None:
        self.burst, self.per_second, self.clock = burst, per_second, clock
        self._lock = threading.Lock()
        self._state = _Bucket(burst, clock())

    def take(self, tokens: float = 1.0) -> float:
        """Take the tokens and return 0, or take none and return the seconds to wait."""
        with self._lock:
            return _take(self._state, tokens, self.burst, self.per_second, self.clock())

    def give_back(self, tokens: float = 1.0) -> None:
        with self._lock:
            self._state.tokens = min(self.burst, self._state.tokens + tokens)


def _take(state: _Bucket, tokens: float, burst: float, per_second: float, now: float) -> float:
    state.tokens = min(burst, state.tokens + max(0.0, now - state.at) * per_second)
    state.at = now
    if state.tokens >= tokens:
        state.tokens -= tokens
        return 0.0
    if per_second <= 0:
        return math.inf
    return (tokens - state.tokens) / per_second


class ClientBuckets:
    """A bucket per client, keyed by a hash of its address with a per-process random key.

    The table holds at most `size` clients; past that the one seen longest ago
    goes. An entry also goes once its bucket would be full again, since a full
    bucket is what a new client gets anyway.
    """

    def __init__(
        self,
        burst: float,
        per_minute: float,
        *,
        size: int = 10_000,
        clock: Clock = time.monotonic,
        salt: bytes | None = None,
    ) -> None:
        self.burst, self.per_second, self.size, self.clock = burst, per_minute / 60, size, clock
        self._salt = secrets.token_bytes(32) if salt is None else salt
        self._lock = threading.Lock()
        self._table: OrderedDict[bytes, _Bucket] = OrderedDict()

    @property
    def lifetime(self) -> float:
        """Seconds after which an idle entry's bucket is full again."""
        return math.inf if self.per_second <= 0 else self.burst / self.per_second

    def key(self, address: str) -> bytes:
        return hashlib.blake2b(
            client_key(address).encode(), key=self._salt, digest_size=16
        ).digest()

    def __len__(self) -> int:
        return len(self._table)

    def __contains__(self, address: str) -> bool:
        return self.key(address) in self._table

    def take(self, address: str, tokens: float = 1.0) -> float:
        key = self.key(address)
        with self._lock:
            now = self.clock()
            self._expire(now)
            state = self._table.pop(key, None) or _Bucket(self.burst, now)
            wait = _take(state, tokens, self.burst, self.per_second, now)
            self._table[key] = state  # now the most recently seen
            while len(self._table) > self.size:
                self._table.popitem(last=False)
            return wait

    def give_back(self, address: str, tokens: float = 1.0) -> None:
        with self._lock:
            state = self._table.get(self.key(address))
            if state is not None:
                state.tokens = min(self.burst, state.tokens + tokens)

    def _expire(self, now: float) -> None:
        # Oldest first, so the scan stops at the first entry still in use.
        while self._table:
            key, state = next(iter(self._table.items()))
            if now - state.at < self.lifetime:
                return
            del self._table[key]


class Slots:
    """A few slots for database work, shared by every caller, with a bounded wait."""

    def __init__(self, count: int = 4, wait_seconds: float = 3) -> None:
        self.count, self.wait_seconds = count, wait_seconds
        self._semaphore = threading.BoundedSemaphore(count)

    def acquire(self) -> bool:
        """Take a slot, waiting at most wait_seconds; False if none came free."""
        # A zero wait must not block at all.
        if self.wait_seconds <= 0:
            return self._semaphore.acquire(blocking=False)
        return self._semaphore.acquire(timeout=self.wait_seconds)

    def release(self) -> None:
        self._semaphore.release()

    @contextmanager
    def hold(self) -> Iterator[None]:
        if not self.acquire():
            raise Busy("every database slot is taken")
        try:
            yield
        finally:
            self.release()


def client_address(
    headers: Mapping[str, str], peer: str | None, order: Sequence[str] = DEFAULT_ADDRESS_HEADERS
) -> tuple[str, str]:
    """The client's address and where it came from (a header name, or "peer").

    X-Forwarded-For gives its first entry, the one the first proxy saw. Any of
    these can be forged by a client that reaches the service without passing
    through Cloudflare, and the first X-Forwarded-For entry by anyone (D82).
    """
    for name in order:
        value = headers.get(name, "").strip()
        if name == "x-forwarded-for":
            value = value.split(",")[0].strip()
        if value:
            return value[:64], name
    return peer or "unknown", PEER


def client_key(address: str) -> str:
    """The form of an address that one client is counted under.

    An IPv6 subscriber is given at least a /64, so one host could take a fresh
    address, and a fresh bucket, for every request: count the /64 as one
    client. An IPv4-mapped IPv6 address is its IPv4 address, and every way of
    writing one address counts as one. Anything that is not an address is
    counted as given.
    """
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
    return str(parsed)


def _headers(scope: Scope) -> dict[str, str]:
    found: dict[str, str] = {}
    for raw_name, raw_value in scope.get("headers", ()):
        name = raw_name.decode("latin-1").lower()
        # The first of a repeated header, as a proxy in front would have set it.
        found.setdefault(name, raw_value.decode("latin-1"))
    return found


def classify(path: str, rules: Sequence[tuple[str, Cost]] = ()) -> Cost:
    """The cost of a path: the first rule whose prefix matches, else the page or the API."""
    for prefix, cost in rules:
        if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
            return cost
    return PAGE if path == "/" else API


@dataclass
class Limiter:
    """Every limit the service applies, as plain objects the middleware and tools share."""

    settings: Settings = field(default_factory=Settings)
    clock: Clock = time.monotonic
    salt: bytes | None = None

    def __post_init__(self) -> None:
        s = self.settings
        self.clients = ClientBuckets(
            s.client_burst, s.client_per_minute, size=s.clients, clock=self.clock, salt=self.salt
        )
        self.everyone = TokenBucket(s.global_burst, s.global_per_second, clock=self.clock)
        self.slots = Slots(s.db_slots, s.db_wait_seconds)
        self._in_flight = 0
        self._lock = threading.Lock()

    def admit(self, address: str, cost: Cost) -> tuple[str, float] | None:
        """None to go ahead, else why not ("client" or "everyone") and the wait in seconds."""
        if not self.settings.enabled or cost.tokens <= 0:
            return None
        wait = self.clients.take(address, cost.tokens)
        if wait:
            return "client", wait
        wait = self.everyone.take(cost.tokens)
        if wait:
            # The refusal is the service's, not the client's: leave its own allowance alone.
            self.clients.give_back(address, cost.tokens)
            return "everyone", wait
        return None

    def give_back(self, address: str, cost: Cost) -> None:
        """Return what admit took, when a later layer refused the request."""
        if not self.settings.enabled or cost.tokens <= 0:
            return
        self.clients.give_back(address, cost.tokens)
        self.everyone.give_back(cost.tokens)

    def enter(self) -> bool:
        with self._lock:
            if self._in_flight >= self.settings.in_flight:
                return False
            self._in_flight += 1
            return True

    def leave(self) -> None:
        with self._lock:
            self._in_flight -= 1


def retry_after(seconds: float) -> str:
    # A bucket that never refills gives an endless wait: ask for an hour.
    return str(max(1, math.ceil(min(3600.0, seconds))))


class LimitMiddleware:
    """ASGI middleware in front of every path, mounted sub-applications included.

    It records in the request's state where the address came from
    ("client_source", a header name) and, when it refused, why ("limited"),
    for the request log. It never records the address.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: Limiter,
        free: Sequence[str] = (),
        rules: Sequence[tuple[str, Cost]] = (),
        page: Callable[[str], str] = lambda text: text,
    ) -> None:
        self.app, self.limiter, self.free, self.rules, self.page = app, limiter, free, rules, page

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        cost = FREE if path in self.free else classify(path, self.rules)
        if cost.tokens <= 0 and not cost.reads_database:
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        peer = scope.get("client")
        address, source = client_address(
            _headers(scope), peer[0] if peer else None, self.limiter.settings.address_headers
        )
        state["client_source"] = source
        refused = self.limiter.admit(address, cost)
        if refused is not None:
            reason, wait = refused
            state["limited"] = reason
            if reason == "client":
                await self._refuse(send, cost, 429, TOO_MANY, wait)
            else:
                await self._refuse(send, cost, 503, BUSY, wait)
            return
        if not cost.reads_database:
            await self.app(scope, receive, send)
            return
        if not self.limiter.enter():
            # As for the global bucket: the refusal is the service's, so give back what was taken.
            self.limiter.give_back(address, cost)
            state["limited"] = "in_flight"
            await self._refuse(send, cost, 503, BUSY, BUSY_SECONDS)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.limiter.leave()

    async def _refuse(self, send: Send, cost: Cost, status: int, text: str, wait: float) -> None:
        if cost.html:
            body, kind = self.page(text).encode(), b"text/html; charset=utf-8"
        else:
            code = "too_many_requests" if status == 429 else "busy"
            body = json.dumps({"detail": {"code": code, "message": text}}).encode()
            kind = b"application/json"
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", kind),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                    (b"retry-after", retry_after(wait).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
