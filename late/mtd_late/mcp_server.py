"""The public MCP server at /mcp (ADR-024): the checker's questions for MCP clients.

Three read-only tools ask what the page and the JSON API ask, through the same
web.Checker, so they answer only for the shown lines, drop the refund outlook
while it is off, and refuse the same questions with the same codes and words.
The one thing added is turning a station name into an id, and that never
guesses: a name that is not exactly one station comes back with candidates.

Streamable HTTP, stateless, JSON responses only: no sessions, no streams and
nothing kept between requests. The rate limits in front of every database path
cover /mcp too (D82), and tool code reads through the same few database slots.
"""

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Any, TypedDict

from fastapi import FastAPI
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ContentBlock, TextContent, ToolAnnotations
from pydantic import Field
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from mtd_late.causes import Outlook
from mtd_late.londontime import AskedTimeError, london
from mtd_late.lookup import Answer, Reason, Refused, StationInfo, Verdict
from mtd_late.web import (
    NO_STORE,
    Checker,
    Failure,
    Unavailable,
    failure,
    lines_json,
    station_json,
    stations_json,
)

log = logging.getLogger("mtd_late.mcp")

PATH = "/mcp"
# The service's own names, and local runs (a Host check is about which names
# the service answers under; a local name reaches nothing a public one does not).
DEFAULT_HOSTS = ("late.karshvashi.com", "mtd-late.onrender.com", "localhost:*", "127.0.0.1:*")
# A tool call is a few hundred bytes; nothing an honest client sends comes near this.
MAX_BODY = 64 * 1024
# The API's own limit on every field (web.py).
MAX_FIELD = 40
OFF = {"0", "off", "false", "no"}
# The tools' interface, as serverInfo.version: raised when a tool or field goes or
# changes meaning, not when a field is added (ADR-024).
INTERFACE_VERSION = "1"

NOT_POST = (
    "Send MCP requests to this address by POST. It answers each with JSON and opens no stream."
)
FAILED = "Something went wrong answering that. Try again in a minute."
NOT_ONE = (
    "No single station on this line goes by that name. "
    "Ask again with the id of one of the candidates."
)

SERVER_INSTRUCTIONS = (
    "Was my train really late? checks one trip on a London Underground line against the "
    "train times it recorded: whether it took 15 or more minutes longer than usual. "
    "Call list_lines for the line ids, find_stations to turn a station name into an id, "
    "then check_trip. Report a not_known answer as not known, with its reason. "
    "Only TfL decides refunds; this server does not."
)
LIST_LINES = (
    "List the lines the checker answers for, with each line's id and name. Use the id as "
    "`line` in find_stations and check_trip. A line that is not listed is refused."
)
FIND_STATIONS = (
    "Find stations on one line by name. Matching ignores case, punctuation and a trailing "
    "'station'; an empty query lists every station on the line in line order. Each "
    "candidate has its id, its name, whether it is an end of the line (trips that start "
    "or end at one are not covered) and its place along the line. It never picks one "
    "station for you."
)
CHECK_TRIP = (
    "Check whether one trip on a London Underground line took 15 or more minutes longer "
    "than usual, from the train times the checker recorded. Give the line id, the two "
    "stations (ids, or names as TfL spells them, in any case) and the time the passenger "
    "was at the first station, in London local time as YYYY-MM-DDTHH:MM, within the last "
    "28 days. A name that is not exactly one station on the line fails with the "
    "candidates: ask again with an id.\n"
    "Verdicts: late_15 means the trip took 15 or more minutes longer than usual. "
    "not_late_15 means it was not 15 or more minutes over usual; that is not the same as "
    "on time. no_train means unclear: no train was seen making the trip within 90 minutes of "
    "the time asked; do not report it as late, or as not late or on time. not_known means the checker cannot say and `reason` "
    "says why (not_loaded, special_timetable, outside_service_hours, collection_gap, "
    "too_few_days): report it as not known, with that reason, never as late or not late. "
    "`answered` is false exactly when the verdict is not_known.\n"
    "This tool does not decide refunds: only TfL does. Questions the checker will not "
    "answer (an unknown line or station, the same station twice, an end of the line, no "
    "direct train, a time in the future or more than 28 days ago, a clock time that was "
    "skipped or happened twice) come back as errors with the JSON API's code and message."
)
READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

LineId = Annotated[str, Field(max_length=MAX_FIELD, description="A line id from list_lines.")]
StationRef = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_FIELD,
        description="A station id from find_stations, or the station's name.",
    ),
]


# The JSON API's bodies, as output schemas. Every key is the API's; check_trip adds
# `answered`. tests/late/test_mcp.py holds these to the API's answers.
class LineOut(TypedDict):
    id: str
    name: str
    label: str
    refund_minutes: int | None


class LinesOut(TypedDict):
    lines: list[LineOut]


class StationOut(TypedDict):
    id: str
    name: str
    is_terminus: bool
    line_order: int


class StationsOut(TypedDict):
    line: str
    stations: list[StationOut]


class StationName(TypedDict):
    id: str
    name: str


# Two shapes for an answer, as answer_json gives two: while the refund outlook is
# off (ADR-023 not yet accepted) the schema names neither `cause` nor `refund`, so
# tools/list says no more about refunds than /trips does.
PlainSaidOut = TypedDict(
    "PlainSaidOut",
    {
        "from": str | None,
        "to": str | None,
        "status": str | None,
        "reason": str | None,
        "planned": bool | None,
    },
)

SaidOut = TypedDict(
    "SaidOut",
    {
        "from": str | None,
        "to": str | None,
        "status": str | None,
        "reason": str | None,
        "cause": str | None,
        "planned": bool | None,
    },
)


class RefundOut(TypedDict):
    outlook: Outlook
    because: str
    refund_minutes: int | None


PlainTripOut = TypedDict(
    "PlainTripOut",
    {
        "line": str,
        "line_name": str,
        "from": StationName,
        "to": StationName,
        "asked_at": str | None,
        "asked_at_london": str,
        "verdict": Verdict,
        "reason": Reason | None,
        "message": str,
        "took_minutes": float | None,
        "usual_minutes": float | None,
        "compared_days": int,
        "late_minutes": int | None,
        "arrived_at": str | None,
        "tfl_said": list[PlainSaidOut],
        "status_not_recorded": bool,
        "strike_day": bool,
        "data_to": str | None,
        "answered": bool,
    },
)

TripOut = TypedDict(
    "TripOut",
    {
        "line": str,
        "line_name": str,
        "from": StationName,
        "to": StationName,
        "asked_at": str | None,
        "asked_at_london": str,
        "verdict": Verdict,
        "reason": Reason | None,
        "message": str,
        "took_minutes": float | None,
        "usual_minutes": float | None,
        "compared_days": int,
        "late_minutes": int | None,
        "arrived_at": str | None,
        "tfl_said": list[SaidOut],
        "status_not_recorded": bool,
        "strike_day": bool,
        "data_to": str | None,
        "refund": RefundOut | None,
        "answered": bool,
    },
)


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether /mcp is served: LATE_MCP, on unless 0, off, false or no."""
    env = os.environ if environ is None else environ
    return env.get("LATE_MCP", "").strip().lower() not in OFF


def allowed_hosts(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The Host headers /mcp answers: LATE_MCP_ALLOWED_HOSTS (comma-separated), else
    DEFAULT_HOSTS. "name:*" allows any port."""
    env = os.environ if environ is None else environ
    listed = [h.strip() for h in env.get("LATE_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return tuple(listed) or DEFAULT_HOSTS


def _origins(hosts: Sequence[str]) -> list[str]:
    # Browsers send Origin; the service's own pages are the only origins it knows.
    return [f"http://{h}" if h.endswith(":*") else f"https://{h}" for h in hosts]


# ---- station names --------------------------------------------------------------------

_TRAILING = re.compile(r"(?: underground| tube)? station$")
_BRACKETS = re.compile(r"\s*\([^)]*\)\s*$")


def _words(text: str) -> str:
    """Lower case, "&" as "and", no apostrophes or full stops, words split on the rest."""
    folded = text.casefold().replace("&", " and ")
    folded = re.sub(r"[.'\u2019`]", "", folded)
    return " ".join(re.sub(r"[^0-9a-z]+", " ", folded).split())


def _key(text: str) -> str:
    return _TRAILING.sub("", _words(text))


def _names(station: StationInfo) -> set[str]:
    """The keys a station answers to: its name, and its name without a bracket
    ("Shepherd's Bush (Central)" is also "shepherds bush")."""
    return {_key(station.name), _key(_BRACKETS.sub("", station.name))} - {""}


def exact(stations: Sequence[StationInfo], ref: str) -> list[StationInfo]:
    """The stations `ref` names exactly: by id (any case), else by name."""
    by_id = [s for s in stations if s.station_id.casefold() == ref.strip().casefold()]
    if by_id:
        return by_id
    key = _key(ref)
    return [s for s in stations if key and key in _names(s)]


def candidates(stations: Sequence[StationInfo], query: str) -> list[StationInfo]:
    """Stations with a word of their name starting as the query does, in line order."""
    key = _key(query)
    if not key:
        return list(stations)
    starts = re.compile(rf"(?:^| ){re.escape(key)}")
    found = [s for s in stations if any(starts.search(name) for name in _names(s))]
    return found or exact(stations, query)


class NotOneStation(Exception):
    """A station the caller named matches no station, or more than one, on the line."""

    def __init__(self, found: Sequence[StationInfo]) -> None:
        super().__init__("not one station")
        self.found = tuple(found)

    def detail(self) -> dict[str, object]:
        if not self.found:
            # The API's own refusal, word for word.
            return {"code": "unknown_station", "message": "That station is not on this line."}
        return {
            "code": "ambiguous_station",
            "message": NOT_ONE,
            "candidates": [station_json(s) for s in self.found],
        }


def resolve(stations: Sequence[StationInfo], ref: str) -> str:
    """The id of the one station `ref` names, or NotOneStation with the candidates."""
    found = exact(stations, ref)
    if len(found) == 1:
        return found[0].station_id
    raise NotOneStation(found or candidates(stations, ref))


# ---- results --------------------------------------------------------------------------


def _text(*parts: str) -> list[ContentBlock]:
    return [TextContent(type="text", text=part) for part in parts]


def _result(summary: str, body: Mapping[str, object]) -> CallToolResult:
    # The JSON again as text, for clients that read only text (as the spec advises).
    return CallToolResult(
        content=_text(summary, json.dumps(body, ensure_ascii=False)), structured_content=dict(body)
    )


def _error(detail: Mapping[str, object]) -> CallToolResult:
    """A tool error: the message first, then the JSON API's error body."""
    return CallToolResult(
        content=_text(str(detail["message"]), json.dumps({"detail": detail}, ensure_ascii=False)),
        is_error=True,
    )


def _refusal(exc: Failure | NotOneStation) -> CallToolResult:
    if isinstance(exc, NotOneStation):
        return _error(exc.detail())
    _, detail, _ = failure(exc)
    return _error(detail)


MEANING: dict[str, str] = {
    "late_15": "Verdict late_15: 15 or more minutes longer than usual.",
    "not_late_15": (
        "Verdict not_late_15: not 15 or more minutes longer than usual. "
        "That is not the same as on time."
    ),
    "no_train": (
        "Verdict no_train: unclear. No train was seen making this trip within 90 minutes "
        "of the time asked. Do not report it as late, or as not late or on time."
    ),
    "not_known": "Verdict not_known: the checker cannot say. Report it as not known.",
}


def trip_summary(result: Answer, body: Mapping[str, object]) -> str:
    """The text content of an answer: the checker's plain message first."""
    local = london(result.asked_at)
    lines = [
        str(body["message"]),
        (
            f"{result.line_name}, {result.from_station.name} to {result.to_station.name}, "
            f"at {local:%H:%M %Z} on {local.day} {local:%B %Y}."
        ),
        MEANING[result.verdict],
    ]
    if result.reason is not None:
        lines.append(f"Reason: {result.reason}.")
    if result.verdict == "late_15":
        lines.append("Only TfL decides refunds.")
    return "\n".join(lines)


def _note_verdict(ctx: Context | None, verdict: str) -> None:
    """Give the request log the verdict, as /trips does; never the question."""
    request = None if ctx is None else ctx.request_context.request
    state = getattr(request, "state", None)
    if state is not None:
        state.verdict = verdict


def _guarded(name: str, call: Callable[[], CallToolResult]) -> CallToolResult:
    """Every failure as a tool error in the checker's words. An unexpected one is logged
    by its type alone: its text could hold what was asked."""
    try:
        return call()
    except (AskedTimeError, Refused, Unavailable, NotOneStation) as exc:
        return _refusal(exc)
    except Exception as exc:  # noqa: BLE001 - a crash becomes a plain tool error
        log.error(
            json.dumps({"event": "mcp_tool_failed", "tool": name, "error": type(exc).__name__})
        )
        return _error({"code": "internal_error", "message": FAILED})


def build_server(checker: Checker) -> MCPServer[Any]:
    server: MCPServer[Any] = MCPServer(
        name="was-my-train-really-late",
        title="Was my train really late?",
        instructions=SERVER_INSTRUCTIONS,
        website_url="https://late.karshvashi.com",
        version=INTERFACE_VERSION,
        # No subscriptions/listen: nothing here changes while a client waits.
        subscriptions=False,
    )

    @server.tool(name="list_lines", title="Lines", description=LIST_LINES, annotations=READ_ONLY)
    def list_lines() -> Annotated[CallToolResult, LinesOut]:
        def call() -> CallToolResult:
            found = checker.shown_lines()
            names = ", ".join(f"{f.name} ({f.line_id})" for f in found) or "none yet"
            return _result(f"The checker answers for: {names}.", lines_json(found))

        return _guarded("list_lines", call)

    @server.tool(
        name="find_stations", title="Stations", description=FIND_STATIONS, annotations=READ_ONLY
    )
    def find_stations(
        line: LineId,
        query: Annotated[
            str, Field(max_length=MAX_FIELD, description="Part of a station's name.")
        ] = "",
    ) -> Annotated[CallToolResult, StationsOut]:
        def call() -> CallToolResult:
            found = candidates(checker.stations(line), query)
            if not found:
                summary = "No station on this line matches that."
            else:
                summary = f"{len(found)} station{'' if len(found) == 1 else 's'}: " + ", ".join(
                    f"{s.name} ({s.station_id}{', an end of the line' if s.is_terminus else ''})"
                    for s in found
                )
            return _result(summary, stations_json(line, found))

        return _guarded("find_stations", call)

    def check_trip(
        line: LineId,
        from_station: StationRef,
        to_station: StationRef,
        at: Annotated[
            str,
            Field(
                max_length=MAX_FIELD,
                description="When the passenger was at the first station, London local "
                "time, such as 2026-12-10T08:20.",
            ),
        ],
        ctx: Context | None = None,
    ) -> CallToolResult:
        def call() -> CallToolResult:
            result = checker.trip(line, from_station, to_station, at, resolve=resolve)
            _note_verdict(ctx, result.verdict)
            body = {**checker.trip_json(result), "answered": result.verdict != "not_known"}
            return _result(trip_summary(result, body), body)

        return _guarded("check_trip", call)

    # The output schema is read from the return type, so it is chosen here.
    shape = TripOut if checker.outlook else PlainTripOut
    check_trip.__annotations__["return"] = Annotated[CallToolResult, shape]
    server.tool(
        name="check_trip", title="Check a trip", description=CHECK_TRIP, annotations=READ_ONLY
    )(check_trip)

    return server


class Endpoint:
    """/mcp as an ASGI app: POST goes to the SDK's stateless, JSON-only transport;
    every other method is 405, since nothing here streams (GET would open a stream)."""

    def __init__(self, checker: Checker, hosts: Sequence[str], *, max_body: int = MAX_BODY) -> None:
        # The SDK logs a tool's refusals and rejected Host headers at INFO and WARNING;
        # the request log says enough, and the service keeps no question in its logs.
        logging.getLogger("mcp").setLevel(logging.ERROR)
        self.server = build_server(checker)
        # The Starlette app this returns is not mounted (only /mcp's route is): the call
        # is made for the session manager it creates with these transport settings.
        # session_manager below raises if a later SDK stops creating it here.
        self.server.streamable_http_app(
            streamable_http_path=PATH,
            stateless_http=True,
            json_response=True,
            max_request_body_size=max_body,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=list(hosts),
                allowed_origins=_origins(hosts),
            ),
        )
        self.manager = self.server.session_manager
        self.route = Route(PATH, self)

    @asynccontextmanager
    async def lifespan(self, _: FastAPI) -> AsyncIterator[None]:
        async with self.manager.run():
            yield

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # FastAPI names only its own routes in the scope; the request log reads it.
        scope["route"] = self.route
        if scope.get("method") != "POST":
            refusal = JSONResponse(
                {"detail": {"code": "method_not_allowed", "message": NOT_POST}},
                status_code=405,
                headers={**NO_STORE, "Allow": "POST"},
            )
            await refusal(scope, receive, send)
            return

        async def no_store(message: Message) -> None:
            # An answer is never cached, here or at the edge.
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                if not any(name.lower() == b"cache-control" for name, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.manager.handle_request(scope, receive, no_store)
