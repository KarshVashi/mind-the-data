"""Rate limits and the cap on database work (D82): the plain objects, then the service.

Time is a fake clock, and a wait for a database slot is zero or ends as soon
as another thread lets go, so nothing here sleeps. The service tests need no database: every limit applies before one
is reached.
"""

import asyncio
import json
import threading

import httpx
import pytest
from fastapi import FastAPI
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from mtd_late.limits import (
    API,
    BUSY,
    BUSY_SECONDS,
    DEFAULT_ADDRESS_HEADERS,
    FREE,
    PAGE,
    PEER,
    TOO_MANY,
    Busy,
    ClientBuckets,
    Cost,
    Limiter,
    Settings,
    Slots,
    TokenBucket,
    classify,
    client_address,
    client_key,
    retry_after,
)
from mtd_late.web import WAKE_SECONDS, create_app


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# ---- one bucket per client -------------------------------------------------------------


def test_a_burst_is_allowed_then_refused_with_the_wait() -> None:
    clock = Clock()
    buckets = ClientBuckets(3, 60, clock=clock)  # one token a second
    assert [buckets.take("a") for _ in range(3)] == [0, 0, 0]
    assert buckets.take("a") == pytest.approx(1.0)


def test_a_bucket_refills_with_time() -> None:
    clock = Clock()
    buckets = ClientBuckets(2, 30, clock=clock)  # one token every 2 seconds
    buckets.take("a")
    buckets.take("a")
    assert buckets.take("a") == pytest.approx(2.0)
    clock.advance(2)
    assert buckets.take("a") == 0
    assert buckets.take("a") > 0
    clock.advance(3600)
    # Never more than the burst, however long the wait.
    assert [buckets.take("a") for _ in range(3)][-1] > 0


def test_clients_are_limited_apart() -> None:
    buckets = ClientBuckets(1, 1, clock=Clock())
    assert buckets.take("a") == 0
    assert buckets.take("a") > 0
    assert buckets.take("b") == 0


def test_the_table_never_holds_more_than_its_size() -> None:
    clock = Clock()
    buckets = ClientBuckets(5, 1, size=2, clock=clock)
    for address in ("a", "b", "c"):
        buckets.take(address)
        clock.advance(1)
    assert len(buckets) == 2
    # The one seen longest ago went first.
    assert "a" not in buckets
    assert "b" in buckets
    assert "c" in buckets


def test_seeing_a_client_again_keeps_it_in_the_table() -> None:
    clock = Clock()
    buckets = ClientBuckets(5, 1, size=2, clock=clock)
    buckets.take("a")
    buckets.take("b")
    buckets.take("a")
    buckets.take("c")
    assert "a" in buckets
    assert "b" not in buckets


def test_an_entry_expires_once_its_bucket_would_be_full_again() -> None:
    clock = Clock()
    buckets = ClientBuckets(4, 60, clock=clock)  # full again 4 seconds after its last use
    buckets.take("a")
    clock.advance(3.9)
    buckets.take("b")
    assert "a" in buckets
    clock.advance(0.2)
    buckets.take("b")
    assert "a" not in buckets
    assert len(buckets) == 1


def test_addresses_are_kept_only_as_hashes_with_a_key_per_process() -> None:
    one, two = ClientBuckets(1, 1), ClientBuckets(1, 1)
    one.take("203.0.113.7")
    assert one.key("203.0.113.7") != two.key("203.0.113.7")
    assert b"203.0.113.7" not in one.key("203.0.113.7")
    assert all(len(key) == 16 for key in one._table)


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("198.51.100.7", "198.51.100.7"),
        ("2001:db8:1:2::1", "2001:db8:1:2::/64"),
        ("2001:DB8:1:2:ffff:0:0:9", "2001:db8:1:2::/64"),
        ("::ffff:198.51.100.7", "198.51.100.7"),
        ("unknown", "unknown"),
        ("not an address", "not an address"),
    ],
)
def test_a_client_is_counted_by_its_address_or_its_ipv6_64(address: str, key: str) -> None:
    assert client_key(address) == key


def test_addresses_in_one_ipv6_64_share_a_bucket() -> None:
    buckets = ClientBuckets(2, 0, clock=Clock())
    assert buckets.take("2001:db8::0") == 0
    assert buckets.take("2001:db8::1") == 0
    assert buckets.take("2001:DB8:0::2") > 0
    assert len(buckets) == 1
    # The next /64 is another client, and so is an IPv4 client.
    assert buckets.take("2001:db8:0:1::1") == 0
    assert buckets.take("::ffff:198.51.100.7") == 0
    assert buckets.take("198.51.100.7") == 0
    assert buckets.take("198.51.100.7") > 0


def test_a_global_bucket() -> None:
    clock = Clock()
    everyone = TokenBucket(2, 1, clock=clock)
    assert (everyone.take(), everyone.take()) == (0, 0)
    assert everyone.take() == pytest.approx(1.0)
    clock.advance(1)
    assert everyone.take() == 0


def test_a_bucket_that_never_refills_asks_for_the_longest_wait() -> None:
    assert retry_after(TokenBucket(0, 0).take()) == "3600"
    assert retry_after(0.2) == "1"


# ---- who the client is ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        (
            {
                "cf-connecting-ip": "198.51.100.1",
                "true-client-ip": "198.51.100.2",
                "x-forwarded-for": "198.51.100.3",
            },
            ("198.51.100.1", "cf-connecting-ip"),
        ),
        (
            {"true-client-ip": "198.51.100.2", "x-forwarded-for": "198.51.100.3"},
            ("198.51.100.2", "true-client-ip"),
        ),
        (
            {"x-forwarded-for": "198.51.100.3, 10.0.0.1, 10.0.0.2"},
            ("198.51.100.3", "x-forwarded-for"),
        ),
        ({"cf-connecting-ip": "  ", "x-forwarded-for": ""}, ("10.9.9.9", PEER)),
        ({}, ("10.9.9.9", PEER)),
    ],
)
def test_the_client_address_is_found_in_order(
    headers: dict[str, str], expected: tuple[str, str]
) -> None:
    assert client_address(headers, "10.9.9.9") == expected


def test_no_address_at_all_is_one_client() -> None:
    assert client_address({}, None) == ("unknown", PEER)


def test_the_order_can_be_changed() -> None:
    headers = {"cf-connecting-ip": "198.51.100.1", "x-forwarded-for": "198.51.100.3"}
    assert client_address(headers, None, ("x-forwarded-for",)) == (
        "198.51.100.3",
        "x-forwarded-for",
    )


def test_forged_addresses_do_not_get_past_the_global_ceiling() -> None:
    settings = Settings(client_burst=100, global_burst=3, global_per_second=0)
    limiter = Limiter(settings, clock=Clock())
    admitted = [limiter.admit(f"198.51.100.{n}", API) for n in range(3)]
    assert admitted == [None, None, None]
    refused = limiter.admit("198.51.100.200", API)
    assert refused is not None
    assert refused[0] == "everyone"


def test_a_global_refusal_leaves_the_clients_own_allowance_alone() -> None:
    settings = Settings(client_burst=1, client_per_minute=0, global_burst=1, global_per_second=0)
    limiter = Limiter(settings, clock=Clock())
    assert limiter.admit("b", API) is None
    refused = limiter.admit("a", API)
    assert refused is not None
    assert refused[0] == "everyone"
    limiter.everyone.give_back()
    assert limiter.admit("a", API) is None


def test_free_requests_and_a_switched_off_limiter_take_nothing() -> None:
    limiter = Limiter(Settings(client_burst=0, global_burst=0), clock=Clock())
    assert limiter.admit("a", FREE) is None
    off = Limiter(Settings(enabled=False, client_burst=0, global_burst=0), clock=Clock())
    assert off.admit("a", API) is None


# ---- database slots ----------------------------------------------------------------


def test_slots_refuse_without_waiting_once_all_are_taken() -> None:
    slots = Slots(2, 0)
    assert slots.acquire()
    with slots.hold(), pytest.raises(Busy), slots.hold():
        pass
    slots.release()
    with slots.hold():
        pass


def test_a_waiting_read_gets_the_slot_once_another_lets_it_go() -> None:
    slots = Slots(1, wait_seconds=5)
    assert slots.acquire()
    waiting, result = threading.Event(), []

    def wait_for_slot() -> None:
        waiting.set()
        result.append(slots.acquire())

    thread = threading.Thread(target=wait_for_slot)
    thread.start()
    waiting.wait()
    slots.release()
    thread.join(timeout=5)
    assert result == [True]
    slots.release()


def test_a_waiting_read_gives_up_after_its_wait() -> None:
    slots = Slots(1, wait_seconds=0.01)
    assert slots.acquire()
    assert not slots.acquire()
    with pytest.raises(Busy), slots.hold():
        pass
    slots.release()
    assert slots.acquire()


def test_in_flight_requests_are_capped() -> None:
    limiter = Limiter(Settings(in_flight=2))
    assert (limiter.enter(), limiter.enter(), limiter.enter()) == (True, True, False)
    limiter.leave()
    assert limiter.enter()


# ---- settings and costs ---------------------------------------------------------------


def test_the_defaults() -> None:
    settings = Settings.from_env({})
    assert settings == Settings()
    assert (settings.client_burst, settings.client_per_minute) == (30, 12)
    assert (settings.global_burst, settings.global_per_second) == (60, 5)
    assert (settings.db_slots, settings.db_wait_seconds, settings.in_flight) == (4, 3, 16)
    assert settings.address_headers == DEFAULT_ADDRESS_HEADERS


def test_settings_come_from_the_environment() -> None:
    settings = Settings.from_env(
        {
            "LATE_LIMITS": "off",
            "LATE_LIMIT_CLIENT_BURST": "5",
            "LATE_LIMIT_CLIENT_PER_MINUTE": "2.5",
            "LATE_LIMIT_GLOBAL_BURST": "7",
            "LATE_LIMIT_GLOBAL_PER_SECOND": "1",
            "LATE_LIMIT_IN_FLIGHT": "3",
            "LATE_DB_SLOTS": "2",
            "LATE_DB_WAIT_SECONDS": "0.5",
            "LATE_LIMIT_CLIENTS": "100",
            "LATE_CLIENT_ADDRESS_HEADERS": " X-Forwarded-For ",
        }
    )
    assert settings == Settings(
        enabled=False,
        client_burst=5,
        client_per_minute=2.5,
        global_burst=7,
        global_per_second=1,
        in_flight=3,
        db_slots=2,
        db_wait_seconds=0.5,
        clients=100,
        address_headers=("x-forwarded-for",),
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LATE_LIMIT_CLIENT_BURST", "-1"),
        ("LATE_LIMIT_CLIENT_BURST", "many"),
        ("LATE_LIMIT_CLIENT_BURST", "nan"),
        ("LATE_LIMIT_CLIENT_BURST", "inf"),
        # A burst that cannot pay for one request, or a rate that never
        # refills, would lock people out rather than switch the limit off.
        ("LATE_LIMIT_CLIENT_BURST", "0"),
        ("LATE_LIMIT_CLIENT_BURST", "0.5"),
        ("LATE_LIMIT_CLIENT_PER_MINUTE", "0"),
        ("LATE_LIMIT_GLOBAL_BURST", "0"),
        ("LATE_LIMIT_GLOBAL_PER_SECOND", "0"),
        ("LATE_LIMIT_IN_FLIGHT", "0"),
        ("LATE_DB_SLOTS", "0"),
        ("LATE_LIMIT_CLIENTS", "0"),
        ("LATE_DB_WAIT_SECONDS", "-3"),
    ],
)
def test_a_bad_setting_falls_back_to_its_default_and_says_so(
    name: str, value: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("WARNING", logger="mtd_late.limits"):
        settings = Settings.from_env({name: value})
    assert settings == Settings()
    (line,) = [r.message for r in caplog.records if r.name == "mtd_late.limits"]
    assert json.loads(line)["setting"] == name


def test_the_smallest_allowed_settings_are_taken() -> None:
    settings = Settings.from_env(
        {
            "LATE_LIMIT_CLIENT_BURST": "1",
            "LATE_LIMIT_CLIENT_PER_MINUTE": "0.1",
            "LATE_LIMIT_GLOBAL_BURST": "1",
            "LATE_LIMIT_GLOBAL_PER_SECOND": "0.01",
            "LATE_DB_WAIT_SECONDS": "0",
        }
    )
    assert (settings.client_burst, settings.client_per_minute) == (1, 0.1)
    assert (settings.global_burst, settings.global_per_second) == (1, 0.01)
    assert settings.db_wait_seconds == 0


def test_a_bad_setting_still_lets_the_service_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LATE_LIMIT_CLIENT_BURST", "thirty")
    app = create_app(None, retry_delay=0, sleep=lambda _: None)
    assert app.state.limiter.settings.client_burst == Settings().client_burst
    assert send(app, "/live")[0].status_code == 200


def test_paths_are_costed_by_rule_then_as_the_page_or_the_api() -> None:
    tools = Cost("tools", tokens=2)
    rules = (("/mcp", tools),)
    assert classify("/", rules) is PAGE
    assert classify("/trips", rules) is API
    assert classify("/mcp", rules) is tools
    assert classify("/mcp/messages", rules) is tools
    assert classify("/mcpx", rules) is API


# ---- the service ---------------------------------------------------------------------


def send(
    app: FastAPI, path: str, headers: dict[str, str] | None = None, times: int = 1
) -> list[httpx.Response]:
    async def run() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://late.test") as client:
            return [await client.get(path, headers=headers) for _ in range(times)]

    return asyncio.run(run())


def limited_app(**settings: object) -> FastAPI:
    """No database, and limits small enough to reach in a few requests."""
    values: dict[str, object] = {"client_burst": 2, "client_per_minute": 0, "db_wait_seconds": 0}
    limiter = Limiter(Settings(**{**values, **settings}), clock=Clock())  # type: ignore[arg-type]
    return create_app(None, retry_delay=0, sleep=lambda _: None, limiter=limiter)


def assert_security_headers(response: httpx.Response) -> None:
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"


TRIPS = "/trips?line=central&from=a&to=b&at=2026-12-10T08:25"


def test_the_api_says_429_with_a_plain_message() -> None:
    *first, last = send(limited_app(), TRIPS, times=3)
    assert [r.status_code for r in first] == [503, 503]  # no database, but let through
    assert last.status_code == 429
    assert last.json() == {"detail": {"code": "too_many_requests", "message": TOO_MANY}}
    assert last.headers["retry-after"] == "3600"
    assert last.headers["cache-control"] == "no-store"
    assert_security_headers(last)


@pytest.mark.parametrize("path", ["/lines", "/lines/central/stations", "/health", "/nowhere"])
def test_every_path_that_can_reach_the_database_is_limited(path: str) -> None:
    assert send(limited_app(), path, times=3)[-1].status_code == 429


def test_the_page_says_429_as_a_page_with_no_script() -> None:
    response = send(limited_app(), "/", times=3)[-1]
    assert response.status_code == 429
    assert response.headers["content-type"].startswith("text/html")
    assert TOO_MANY in response.text
    assert "<script" not in response.text
    assert 'rel="stylesheet"' in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["retry-after"]
    assert_security_headers(response)


@pytest.mark.parametrize("path", ["/live", "/style.css", "/share.png", "/favicon.ico"])
def test_liveness_and_fixed_files_are_never_limited(path: str) -> None:
    app = limited_app(client_burst=0, global_burst=0, in_flight=1)
    app.state.limiter.enter()  # even with no room for database work
    responses = send(app, path, times=20)
    assert {r.status_code for r in responses} == {404 if path == "/favicon.ico" else 200}


def test_one_client_over_its_limit_leaves_others_alone() -> None:
    app = limited_app()
    send(app, "/lines", {"cf-connecting-ip": "198.51.100.1"}, times=3)
    assert send(app, "/lines", {"cf-connecting-ip": "198.51.100.2"})[0].status_code == 503


def test_a_mounted_application_passes_through_the_limits() -> None:
    def tool(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    app = limited_app()
    app.mount("/tools", Starlette(routes=[Route("/call", tool)]))
    responses = send(app, "/tools/call", times=3)
    assert [r.status_code for r in responses] == [200, 200, 429]
    assert_security_headers(responses[-1])


def test_the_log_records_the_source_and_the_refusal_but_never_the_address(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = limited_app()
    with caplog.at_level("INFO", logger="mtd_late.web"):
        send(app, "/lines", {"cf-connecting-ip": "203.0.113.77"}, times=3)
        send(app, "/live", {"cf-connecting-ip": "203.0.113.77"})
    lines = [r.message for r in caplog.records if r.name == "mtd_late.web"]
    logged = [json.loads(line) for line in lines]
    assert [(e["status"], e["client_source"], e["limited"]) for e in logged] == [
        (503, "cf-connecting-ip", None),
        (503, "cf-connecting-ip", None),
        (429, "cf-connecting-ip", "client"),
        (200, None, None),
    ]
    assert not any("203.0.113.77" in line for line in lines)


def test_without_a_header_the_peer_is_the_client(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO", logger="mtd_late.web"):
        send(limited_app(), "/lines")
    (line,) = [r.message for r in caplog.records if r.name == "mtd_late.web"]
    assert json.loads(line)["client_source"] == PEER
    assert "127.0.0.1" not in line


def test_the_global_ceiling_says_503_busy() -> None:
    app = limited_app(client_burst=10, global_burst=1, global_per_second=0.5)
    first, second = send(app, TRIPS, times=2)
    assert first.status_code == 503
    assert first.json()["detail"]["code"] == "unavailable"
    assert second.status_code == 503
    assert second.json() == {"detail": {"code": "busy", "message": BUSY}}
    assert second.headers["retry-after"] == "2"
    assert second.headers["cache-control"] == "no-store"


def test_too_many_requests_in_flight_says_503_busy(caplog: pytest.LogCaptureFixture) -> None:
    app = limited_app(in_flight=1)
    app.state.limiter.enter()
    with caplog.at_level("INFO", logger="mtd_late.web"):
        (response,) = send(app, "/lines")
    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "busy", "message": BUSY}}
    assert response.headers["retry-after"] == str(BUSY_SECONDS)
    (line,) = [r.message for r in caplog.records if r.name == "mtd_late.web"]
    assert json.loads(line)["limited"] == "in_flight"


def test_a_refusal_for_too_much_in_flight_costs_the_client_nothing() -> None:
    app = limited_app(client_burst=1, global_burst=1, global_per_second=0, in_flight=1)
    limiter = app.state.limiter
    limiter.enter()
    assert send(app, "/lines")[0].json()["detail"]["code"] == "busy"
    limiter.leave()
    # Neither the client's one token nor everyone's one token was spent.
    assert limiter.admit("127.0.0.1", API) is None


def take_every_slot(app: FastAPI) -> None:
    slots = app.state.limiter.slots
    for _ in range(slots.count):
        assert slots.acquire()


def test_with_every_database_slot_taken_the_api_says_busy() -> None:
    app = limited_app(client_burst=10)
    take_every_slot(app)
    (response,) = send(app, TRIPS)
    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "busy", "message": BUSY}}
    assert response.headers["retry-after"] == str(BUSY_SECONDS)
    assert response.headers["cache-control"] == "no-store"
    assert_security_headers(response)


def test_with_every_database_slot_taken_the_page_and_health_say_busy() -> None:
    app = limited_app(client_burst=10)
    take_every_slot(app)
    page, health = send(app, "/")[0], send(app, "/health")[0]
    assert page.status_code == 503
    assert BUSY in page.text
    assert page.headers["retry-after"] == str(BUSY_SECONDS)
    assert health.status_code == 503
    assert health.json() == {"status": "unavailable", "database": "busy"}


def test_a_slot_is_given_back_after_each_read() -> None:
    app = limited_app(client_burst=10, db_slots=1)
    send(app, "/lines", times=3)
    assert app.state.limiter.slots.acquire()


def test_an_unreachable_database_asks_for_a_minute_or_so() -> None:
    (response,) = send(limited_app(), "/lines")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "unavailable"
    assert response.headers["retry-after"] == str(WAKE_SECONDS)


def test_tool_code_shares_the_routes_database_slots() -> None:
    app = limited_app(client_burst=10, db_slots=1)
    assert app.state.db.slots is app.state.limiter.slots
