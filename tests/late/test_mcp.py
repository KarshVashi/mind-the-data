"""The MCP server at /mcp over a real store: each tool, every refusal, and the transport.

Tools are called in process through the SDK's own client, and over HTTP
through Starlette's TestClient (as a context manager, so the app's lifespan
runs the session manager). The JSON API is asked the same questions through
httpx, and the two must agree field for field.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import date
from typing import Any, get_type_hints

import httpx
import pytest
from fastapi import FastAPI
from mcp import Client
from mcp.types import CallToolResult, TextContent
from starlette.testclient import TestClient

from mtd_late import mcp_server
from mtd_late.limits import TOO_MANY, Limiter, Settings
from mtd_late.lookup import StationInfo
from mtd_late.mcp_server import (
    DEFAULT_HOSTS,
    MAX_BODY,
    PlainTripOut,
    TripOut,
    allowed_hosts,
    candidates,
    enabled,
    exact,
    resolve,
)
from mtd_late.web import UNAVAILABLE, create_app

from .helpers import (
    DECEMBER_WEEKDAYS,
    LINE,
    NOW,
    OWED,
    OXC,
    STD,
    Conn,
    add_status,
    at,
    mark_days,
    regular_day,
    seed_line,
)

ASKED = "2026-12-10T08:25"
SITE = "https://late.karshvashi.com"
HANDSHAKE = "2025-11-25"
ACCEPT = {"accept": "application/json, text/event-stream"}


@pytest.fixture(autouse=True)
def _no_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LATE_MCP", "LATE_MCP_ALLOWED_HOSTS", "LATE_LIMITS"):
        monkeypatch.delenv(name, raising=False)


def loaded(conn: Conn) -> None:
    """December's weekdays, with no train leaving STD at 08:30 or 08:40 on Thursday 10th."""
    seed_line(conn)
    for day in DECEMBER_WEEKDAYS:
        if day == date(2026, 12, 10):
            regular_day(conn, day, skip=lambda clock: clock.hour == 8 and 30 <= clock.minute <= 40)
        else:
            regular_day(conn, day)
    mark_days(conn, DECEMBER_WEEKDAYS)


@pytest.fixture
def app(conn: Conn, reader_conninfo: str) -> FastAPI:
    loaded(conn)
    return create_app(reader_conninfo, now=lambda: NOW, outlook=True)


@pytest.fixture
def plain(conn: Conn, reader_conninfo: str) -> FastAPI:
    """As it runs today: the refund outlook off."""
    loaded(conn)
    return create_app(reader_conninfo, now=lambda: NOW, outlook=False)


def down() -> FastAPI:
    return create_app(
        "host=/nonexistent-socket-dir dbname=late user=nobody",
        now=lambda: NOW,
        retry_delay=0,
        sleep=lambda _: None,
    )


def call(app: FastAPI, tool: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
    async def run() -> CallToolResult:
        async with Client(app.state.mcp.server) as client:
            return await client.call_tool(tool, arguments or {})

    return asyncio.run(run())


def texts(result: CallToolResult) -> list[str]:
    return [block.text for block in result.content if isinstance(block, TextContent)]


def detail(result: CallToolResult) -> dict[str, Any]:
    """A tool error's body: the JSON API's error detail."""
    assert result.is_error
    message, body = texts(result)
    found: dict[str, Any] = json.loads(body)["detail"]
    assert found["message"] == message
    return found


def api(app: FastAPI, path: str, params: dict[str, str] | None = None) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://late.test") as client:
            return await client.get(path, params=params)

    return asyncio.run(send())


def question(**changes: str) -> dict[str, str]:
    return {"line": LINE, "from_station": STD, "to_station": OXC, "at": ASKED, **changes}


def as_trip(asked: dict[str, str]) -> dict[str, str]:
    """The same question for /trips."""
    return {
        "line": asked["line"],
        "from": asked["from_station"],
        "to": asked["to_station"],
        "at": asked["at"],
    }


# ---- the tools ----------------------------------------------------------------------------


def test_the_tools_are_three_and_read_only(app: FastAPI) -> None:
    async def run() -> list[Any]:
        async with Client(app.state.mcp.server) as client:
            return (await client.list_tools()).tools

    tools = {tool.name: tool for tool in asyncio.run(run())}
    assert set(tools) == {"list_lines", "find_stations", "check_trip"}
    for tool in tools.values():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.output_schema is not None
    arguments = tools["check_trip"].input_schema["properties"]
    assert set(arguments) == {"line", "from_station", "to_station", "at"}
    assert all(arguments[name]["maxLength"] == 40 for name in arguments)
    described = tools["check_trip"].description or ""
    for words in (
        "not the same as on time",
        "do not report it as late, or as not late or on time",
        "report it as not known",
        "does not decide refunds",
    ):
        assert words in described


def test_list_lines_is_the_apis_list(app: FastAPI) -> None:
    result = call(app, "list_lines")
    assert not result.is_error
    assert result.structured_content == api(app, "/lines").json()
    assert texts(result)[0] == "The checker answers for: Central (central)."


def test_find_stations_by_part_of_a_name(app: FastAPI) -> None:
    result = call(app, "find_stations", {"line": LINE, "query": "oxford"})
    assert result.structured_content == {
        "line": LINE,
        "stations": [{"id": OXC, "name": "Oxford Circus", "is_terminus": False, "line_order": 5}],
    }
    assert texts(result)[0] == "1 station: Oxford Circus (OXC)"


def test_find_stations_with_no_query_is_the_apis_list(app: FastAPI) -> None:
    result = call(app, "find_stations", {"line": LINE})
    assert result.structured_content == api(app, f"/lines/{LINE}/stations").json()
    ends = {s["id"] for s in result.structured_content["stations"] if s["is_terminus"]}
    assert ends == {"EPP", "WRP", "BRE"}
    assert "Epping (EPP, an end of the line)" in texts(result)[0]


def test_find_stations_can_find_nothing(app: FastAPI) -> None:
    result = call(app, "find_stations", {"line": LINE, "query": "Nowhere"})
    assert not result.is_error
    assert result.structured_content == {"line": LINE, "stations": []}


def test_a_late_trip_asked_by_name(app: FastAPI) -> None:
    result = call(app, "check_trip", question(from_station="stratford", to_station="OXFORD CIRCUS"))
    assert not result.is_error
    body = result.structured_content
    assert body is not None
    assert (body["verdict"], body["late_minutes"], body["answered"]) == ("late_15", 20, True)
    assert body["from"] == {"id": STD, "name": "Stratford"}
    summary = texts(result)[0].splitlines()
    assert summary[0] == "Longer than usual by about 20 minutes."
    assert summary[1] == (
        "Central line, Stratford to Oxford Circus, at 08:25 GMT on 10 December 2026."
    )
    assert summary[-1] == "Only TfL decides refunds."
    assert json.loads(texts(result)[1]) == body


def test_a_trip_that_was_not_late(app: FastAPI) -> None:
    result = call(app, "check_trip", question(at="2026-12-10T07:25"))
    body = result.structured_content
    assert body is not None
    assert (body["verdict"], body["answered"]) == ("not_late_15", True)
    assert texts(result)[0].startswith("Within 15 minutes of usual.")
    assert "not the same as on time" in texts(result)[0]


def test_no_train_is_unclear_not_a_verdict_either_way(conn: Conn, app: FastAPI) -> None:
    conn.execute("delete from station_day where london_date = %s", (date(2026, 12, 10),))
    result = call(app, "check_trip", question())
    body = result.structured_content
    assert body is not None
    assert (body["verdict"], body["answered"]) == ("no_train", True)
    assert (
        "Verdict no_train: unclear. No train was seen making this trip within 90 minutes "
        "of the time asked. Do not report it as late, or as not late or on time."
    ) in texts(result)[0]
    assert "not a delay" not in " ".join(texts(result))


@pytest.mark.parametrize(
    ("asked", "reason"),
    [
        # Christmas Eve: TfL's special timetable.
        ("2026-12-24T18:00", "special_timetable"),
        # A Sunday, when no Sundays are loaded to compare with.
        ("2026-12-06T12:00", "too_few_days"),
    ],
)
def test_not_known_is_an_answer_not_an_error(
    conn: Conn, app: FastAPI, asked: str, reason: str
) -> None:
    mark_days(conn, [date(2026, 12, 24), date(2026, 12, 6)])
    regular_day(conn, date(2026, 12, 6))
    result = call(app, "check_trip", question(at=asked))
    assert not result.is_error
    body = result.structured_content
    assert body is not None
    assert (body["verdict"], body["reason"], body["answered"]) == ("not_known", reason, False)
    summary = texts(result)[0].splitlines()
    assert summary[0] == body["message"]
    assert f"Reason: {reason}." in summary
    assert "Report it as not known." in texts(result)[0]


def severe_delays(conn: Conn) -> None:
    """A status run over the late trip, so that tfl_said is not empty."""
    add_status(
        conn,
        at(date(2026, 12, 10), "08:00"),
        at(date(2026, 12, 10), "10:00"),
        "Severe Delays",
        "A signal failure",
        cause="signal_failure",
    )


@pytest.mark.parametrize("setting", ["app", "plain"])
@pytest.mark.parametrize(
    ("asked", "ids"),
    [
        (question(), None),
        (question(at="2026-12-10T07:25"), None),
        (question(at="2026-12-21T08:25"), None),
        (question(at="2026-12-10T03:00"), None),
        (question(at="2026-12-24T18:00"), None),
        # Asked by name: /trips is asked by the ids the names resolve to.
        (
            question(from_station="Stratford", to_station="Oxford Circus"),
            question(),
        ),
    ],
)
def test_the_tool_answers_exactly_as_the_api_does(
    request: pytest.FixtureRequest,
    conn: Conn,
    setting: str,
    asked: dict[str, str],
    ids: dict[str, str] | None,
) -> None:
    """The parity check, with the outlook on and as it runs live (off): the structured
    answer is /trips' JSON plus `answered`."""
    app: FastAPI = request.getfixturevalue(setting)
    severe_delays(conn)
    result = call(app, "check_trip", asked)
    expected = api(app, "/trips", as_trip(ids or asked)).json()
    if asked["at"] == ASKED:
        assert expected["tfl_said"]
    assert result.structured_content == {
        **expected,
        "answered": expected["verdict"] != "not_known",
    }


def test_the_output_schema_has_every_key_the_api_gives(app: FastAPI, reader_conninfo: str) -> None:
    plain = create_app(reader_conninfo, now=lambda: NOW, outlook=False)
    with_outlook = set(api(app, "/trips", as_trip(question())).json())
    assert set(get_type_hints(TripOut)) == with_outlook | {"answered"}
    without = set(api(plain, "/trips", as_trip(question())).json())
    assert set(get_type_hints(PlainTripOut)) == without | {"answered"}


def output_schema(app: FastAPI, tool: str) -> dict[str, Any]:
    async def run() -> list[Any]:
        async with Client(app.state.mcp.server) as client:
            return (await client.list_tools()).tools

    found: dict[str, Any] | None = {t.name: t for t in asyncio.run(run())}[tool].output_schema
    assert found is not None
    return found


def test_with_the_outlook_off_the_schema_names_no_cause_or_refund(plain: FastAPI) -> None:
    schema = json.dumps(output_schema(plain, "check_trip"))
    for word in ("refund", "cause", "likely", "outlook"):
        assert word not in schema


def test_with_the_outlook_on_the_schema_names_the_refund_outlook(app: FastAPI) -> None:
    schema = output_schema(app, "check_trip")
    assert {"refund", "tfl_said"} <= set(schema["properties"])
    assert "likely" in json.dumps(schema)


def test_no_answer_says_a_refund_is_owed(app: FastAPI) -> None:
    for asked in (question(), question(at="2026-12-10T07:25"), question(to_station="WRP")):
        for text in texts(call(app, "check_trip", asked)):
            assert OWED.search(text) is None, OWED.search(text)


# ---- names ------------------------------------------------------------------------------


STATIONS = [
    StationInfo("940GZZLUSPU", "St. Paul's", False, 1),
    StationInfo("940GZZLUSBC", "Shepherd's Bush (Central)", False, 2),
    StationInfo("940GZZLUEAC", "Elephant & Castle", False, 3),
    StationInfo("940GZZLUOXC", "Oxford Circus", False, 4),
    StationInfo("940GZZLUPCC", "Piccadilly Circus", False, 5),
]


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("st pauls", "940GZZLUSPU"),
        ("ST. PAUL’S", "940GZZLUSPU"),
        ("Shepherd's Bush", "940GZZLUSBC"),
        ("shepherds bush (central)", "940GZZLUSBC"),
        ("Elephant and Castle", "940GZZLUEAC"),
        ("Oxford Circus station", "940GZZLUOXC"),
        ("oxford circus underground station", "940GZZLUOXC"),
        ("940gzzluoxc", "940GZZLUOXC"),
    ],
)
def test_a_name_that_is_one_station(ref: str, expected: str) -> None:
    assert resolve(STATIONS, ref) == expected


@pytest.mark.parametrize(
    ("ref", "found"),
    [
        ("circus", ["940GZZLUOXC", "940GZZLUPCC"]),
        # One candidate is still not a match: the caller confirms it.
        ("oxford", ["940GZZLUOXC"]),
        ("nowhere", []),
    ],
)
def test_a_name_that_is_not_exactly_one_station_is_never_guessed(
    ref: str, found: list[str]
) -> None:
    assert exact(STATIONS, ref) == []
    assert [s.station_id for s in candidates(STATIONS, ref)] == found
    with pytest.raises(mcp_server.NotOneStation) as refused:
        resolve(STATIONS, ref)
    assert [s.station_id for s in refused.value.found] == found


def test_an_ambiguous_name_lists_the_candidates(app: FastAPI) -> None:
    found = detail(call(app, "check_trip", question(to_station="Branch")))
    assert found["code"] == "ambiguous_station"
    assert [(c["id"], c["is_terminus"]) for c in found["candidates"]] == [
        ("BRA", False),
        ("BRE", True),
    ]


def test_an_unknown_name_is_refused_as_the_api_refuses_an_unknown_station(app: FastAPI) -> None:
    found = detail(call(app, "check_trip", question(to_station="Nowhere")))
    assert found == api(app, "/trips", as_trip(question(to_station="XXX"))).json()["detail"]


# ---- refusals ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "code"),
    [
        (question(line="nope"), "unknown_line"),
        (question(to_station="XXX"), "unknown_station"),
        (question(to_station=STD), "same_station"),
        (question(to_station="WRP"), "end_of_line"),
        (question(from_station="BNK", to_station="BRA"), "no_direct_train"),
        (question(at="2026-12-26T08:25"), "future"),
        (question(at="2026-11-20T08:25"), "too_old"),
        (question(at="yesterday"), "bad_time"),
        (question(at="2026-03-29T01:30"), "skipped_time"),
        (question(at="2026-10-25T01:30"), "ambiguous_time"),
    ],
)
def test_every_refusal_is_the_apis(app: FastAPI, asked: dict[str, str], code: str) -> None:
    found = detail(call(app, "check_trip", asked))
    assert found["code"] == code
    assert found == api(app, "/trips", as_trip(asked)).json()["detail"]


def test_the_repeated_hour_gives_both_readings(app: FastAPI) -> None:
    found = detail(call(app, "check_trip", question(at="2026-10-25T01:30")))
    assert found["readings"] == ["2026-10-25T01:30+01:00", "2026-10-25T01:30+00:00"]


def test_arguments_are_held_to_the_apis_limits(app: FastAPI) -> None:
    result = call(app, "check_trip", question(to_station="X" * 41))
    assert result.is_error
    assert call(app, "find_stations", {"line": LINE, "query": "X" * 41}).is_error


def add_piccadilly(conn: Conn) -> None:
    """A line loaded every night but not shown yet."""
    conn.execute(
        "insert into line (line_id, line_name, mode_name, refund_minutes)"
        " values ('piccadilly', 'Piccadilly', 'tube', 15)"
    )
    conn.execute(
        "insert into station (line_id, station_id, station_name, is_terminus, line_order)"
        " values ('piccadilly', 'PIC1', 'Holborn', false, 1),"
        " ('piccadilly', 'PIC2', 'Covent Garden', false, 2)"
    )
    conn.execute(
        "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
        " status_intervals, poll_gaps, source_commit)"
        " values ('piccadilly', '2026-12-10', 'weekday', false, 0, 0, 0, 'test')"
    )


def test_a_loaded_line_not_yet_shown_is_refused_as_the_api_refuses_it(
    conn: Conn, app: FastAPI
) -> None:
    add_piccadilly(conn)
    assert [line["id"] for line in call(app, "list_lines").structured_content["lines"]] == [LINE]
    stations = detail(call(app, "find_stations", {"line": "piccadilly"}))
    assert stations == api(app, "/lines/piccadilly/stations").json()["detail"]
    asked = question(line="piccadilly", from_station="Holborn", to_station="Covent Garden")
    found = detail(call(app, "check_trip", asked))
    assert found["code"] == "unknown_line"
    by_id = as_trip(question(line="piccadilly", from_station="PIC1", to_station="PIC2"))
    assert found == api(app, "/trips", by_id).json()["detail"]


def test_with_the_outlook_off_there_is_no_cause_or_refund(conn: Conn, plain: FastAPI) -> None:
    severe_delays(conn)
    body = call(plain, "check_trip", question()).structured_content
    assert body is not None
    assert body["verdict"] == "late_15"
    assert "refund" not in body
    assert body["tfl_said"]
    assert all("cause" not in said for said in body["tfl_said"])


def test_with_the_outlook_on_the_refund_field_is_there(app: FastAPI) -> None:
    body = call(app, "check_trip", question()).structured_content
    assert body is not None
    assert body["refund"]["outlook"] in {"likely", "unlikely", "unclear"}


def test_an_unreachable_database_is_an_error_not_a_verdict() -> None:
    for tool, arguments in (
        ("list_lines", {}),
        ("find_stations", {"line": LINE}),
        ("check_trip", question()),
    ):
        result = call(down(), tool, arguments)
        assert result.structured_content is None
        assert detail(result) == {"code": "unavailable", "message": UNAVAILABLE}
        assert "waking up: try again in a minute" in texts(result)[0]


def test_a_crash_says_nothing_of_the_question(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_: object, **__: object) -> str:
        raise KeyError("Stratford at 08:25")

    monkeypatch.setattr(mcp_server, "resolve", broken)
    with caplog.at_level("INFO"):
        result = call(app, "check_trip", question())
    assert detail(result)["code"] == "internal_error"
    assert "Stratford" not in json.dumps(texts(result))
    assert all("Stratford" not in r.getMessage() for r in caplog.records)
    assert any('"error": "KeyError"' in r.getMessage() for r in caplog.records)


# ---- the switch and the hosts -----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"), [(None, True), ("", True), ("1", True), ("off", False), ("0", False)]
)
def test_the_endpoint_is_on_unless_switched_off(value: str | None, expected: bool) -> None:
    assert enabled({} if value is None else {"LATE_MCP": value}) is expected


def test_the_allowed_hosts_come_from_the_environment() -> None:
    assert allowed_hosts({}) == DEFAULT_HOSTS
    assert "late.karshvashi.com" in DEFAULT_HOSTS
    assert "mtd-late.onrender.com" in DEFAULT_HOSTS
    assert allowed_hosts({"LATE_MCP_ALLOWED_HOSTS": " a.example , b.example:*,"}) == (
        "a.example",
        "b.example:*",
    )


# ---- over HTTP ----------------------------------------------------------------------------


def rpc(method: str, params: dict[str, Any] | None = None, ident: int | None = 1) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if ident is not None:
        message["id"] = ident
    if params is not None:
        message["params"] = params
    return message


INITIALIZE = rpc(
    "initialize",
    {
        "protocolVersion": HANDSHAKE,
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
)


@pytest.fixture
def http(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=SITE) as client:
        yield client


def post(client: TestClient, message: dict[str, Any], **headers: str) -> Any:
    return client.post("/mcp", json=message, headers={**ACCEPT, **headers})


def test_initialize_list_and_call_over_http(http: TestClient) -> None:
    hello = post(http, INITIALIZE)
    assert hello.status_code == 200
    assert hello.headers["content-type"].startswith("application/json")
    assert "mcp-session-id" not in hello.headers
    server = hello.json()["result"]
    assert server["serverInfo"]["name"] == "was-my-train-really-late"
    assert "tools" in server["capabilities"]

    version = {"mcp-protocol-version": HANDSHAKE}
    assert post(http, rpc("notifications/initialized", ident=None), **version).status_code == 202
    listed = post(http, rpc("tools/list", ident=2), **version).json()["result"]["tools"]
    assert sorted(tool["name"] for tool in listed) == ["check_trip", "find_stations", "list_lines"]

    answer = post(
        http, rpc("tools/call", {"name": "check_trip", "arguments": question()}, 3), **version
    )
    assert answer.status_code == 200
    result = answer.json()["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["verdict"] == "late_15"
    assert result["content"][0]["text"].startswith("Longer than usual by about 20 minutes.")


def test_responses_carry_the_security_headers_and_are_never_cached(http: TestClient) -> None:
    for response in (post(http, INITIALIZE), http.get("/mcp")):
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("method", ["GET", "DELETE", "PUT"])
def test_anything_but_post_is_405_and_opens_no_stream(http: TestClient, method: str) -> None:
    response = http.request(method, "/mcp", headers={"accept": "text/event-stream"})
    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.headers["content-type"] == "application/json"
    assert response.json()["detail"]["code"] == "method_not_allowed"


def test_an_unknown_host_is_refused(http: TestClient) -> None:
    response = post(http, INITIALIZE, host="elsewhere.example")
    assert response.status_code == 421
    assert post(http, INITIALIZE, origin="https://elsewhere.example").status_code == 403
    assert post(http, INITIALIZE, origin=SITE).status_code == 200


def test_the_newer_protocol_revision_is_held_to_the_same_checks(http: TestClient) -> None:
    newer = {"mcp-protocol-version": "2026-07-28"}
    assert post(http, INITIALIZE, host="elsewhere.example", **newer).status_code == 421
    padded = {**INITIALIZE, "params": {"pad": "x" * MAX_BODY}}
    assert post(http, padded, **newer).status_code == 413
    answer = post(http, rpc("tools/list"), **newer)
    assert answer.headers["content-type"].startswith("application/json")


def test_the_hosts_can_be_changed(conn: Conn, reader_conninfo: str) -> None:
    app = create_app(reader_conninfo, now=lambda: NOW, mcp_hosts=["late.test"])
    with TestClient(app, base_url="http://late.test") as client:
        assert post(client, INITIALIZE).status_code == 200
        assert post(client, INITIALIZE, host="late.karshvashi.com").status_code == 421


def test_an_oversize_body_is_refused(http: TestClient) -> None:
    padded = {**INITIALIZE, "params": {**INITIALIZE["params"], "pad": "x" * MAX_BODY}}
    response = post(http, padded)
    assert response.status_code == 413


def test_switched_off_it_is_not_there(conn: Conn, reader_conninfo: str) -> None:
    app = create_app(reader_conninfo, now=lambda: NOW, mcp=False)
    with TestClient(app, base_url=SITE) as client:
        assert post(client, INITIALIZE).status_code == 404
        assert client.get("/live").status_code == 200
    assert not hasattr(app.state, "mcp") or app.state.mcp is None


def test_the_environment_switch(
    conn: Conn, reader_conninfo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LATE_MCP", "off")
    app = create_app(reader_conninfo, now=lambda: NOW)
    with TestClient(app, base_url=SITE) as client:
        assert post(client, INITIALIZE).status_code == 404


def test_the_rate_limit_covers_mcp(conn: Conn, reader_conninfo: str) -> None:
    loaded(conn)
    settings = Settings(client_burst=2, client_per_minute=0)
    app = create_app(reader_conninfo, now=lambda: NOW, limiter=Limiter(settings))
    call_trip = rpc("tools/call", {"name": "check_trip", "arguments": question()})
    version = {"mcp-protocol-version": HANDSHAKE}
    with TestClient(app, base_url=SITE) as client:
        first, second, third = (post(client, call_trip, **version) for _ in range(3))
        assert [first.status_code, second.status_code] == [200, 200]
        assert third.status_code == 429
        assert third.json() == {"detail": {"code": "too_many_requests", "message": TOO_MANY}}
        # A tool call costs what a /trips request costs: the client's allowance is spent.
        assert client.get("/trips", params=as_trip(question())).status_code == 429


def test_tool_code_reads_through_the_routes_database_slots(
    conn: Conn, reader_conninfo: str
) -> None:
    loaded(conn)
    settings = Settings(db_slots=1, db_wait_seconds=0)
    app = create_app(reader_conninfo, now=lambda: NOW, limiter=Limiter(settings))
    assert app.state.limiter.slots.acquire()
    found = detail(call(app, "check_trip", question()))
    assert found["code"] == "busy"
    app.state.limiter.slots.release()
    assert not call(app, "check_trip", question()).is_error


def test_the_log_holds_no_question_no_argument_and_no_address(
    http: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    version = {"mcp-protocol-version": HANDSHAKE}
    asked = question(from_station="Stratford", to_station="Oxford Circus")
    with caplog.at_level("DEBUG"):
        post(
            http,
            rpc("tools/call", {"name": "check_trip", "arguments": asked}),
            **version,
            **{"cf-connecting-ip": "203.0.113.77"},
        )
        post(http, rpc("tools/call", {"name": "check_trip", "arguments": question(at="x")}))
        post(http, INITIALIZE, host="elsewhere.example")
    logged = [r.getMessage() for r in caplog.records]
    for secret in ("203.0.113.77", "testclient", "Stratford", "Oxford", "08:25", "2026-12-10"):
        assert not any(secret in line for line in logged), secret
    requests = [json.loads(m) for m in logged if m.startswith('{"event": "request"')]
    assert [(r["route"], r["status"]) for r in requests] == [
        ("/mcp", 200),
        ("/mcp", 200),
        ("/mcp", 421),
    ]
    assert requests[0]["verdict"] == "late_15"
    assert requests[0]["client_source"] == "cf-connecting-ip"
