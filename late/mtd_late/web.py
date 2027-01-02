"""The read-only web service: /live, /health, /lines, /lines/{line}/stations, /trips, /mcp
and the page.

It reads one small database through a read-only user, in read-only
transactions with a 2-second statement limit, and has no AWS access at all
(ADR-022). It logs one JSON line per request, with no IP address and no
question.

/mcp is an MCP server over the same questions (mtd_late.mcp_server, ADR-024).
The JSON API and it share one code path, the Checker below.

Every path that can reach the database is rate limited per client and for
everyone, and database work is capped at a few connections at once (D82,
mtd_late.limits). Client addresses are only hashed in memory, never stored.
"""

import json
import logging
import os
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

import psycopg
from fastapi import FastAPI, Path, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from psycopg.rows import TupleRow
from starlette.middleware.base import RequestResponseEndpoint

from mtd_late.causes import SHOW_REFUND_OUTLOOK
from mtd_late.limits import BUSY, BUSY_SECONDS, Limiter, LimitMiddleware, Settings, Slots
from mtd_late.lines import CHECKER_LINES, SHOWN_LINES
from mtd_late.londontime import AskedTimeError, london, parse_asked_at
from mtd_late.lookup import (
    Answer,
    LineInfo,
    Refused,
    Said,
    StationInfo,
    answer,
    line_info,
    line_stations,
    lines,
    message,
)
from mtd_late.page import SHARE_IMAGE, SHARE_PNG, STYLE, Problem, render
from mtd_late.store import can_do_more_than_read
from mtd_pg.migrate import connect

log = logging.getLogger("mtd_late.web")

Conn = psycopg.Connection[TupleRow]
STATEMENT_TIMEOUT = "2s"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    # Questions travel in the query string; never pass them on to TfL's site.
    "Referrer-Policy": "no-referrer",
}
NO_STORE = {"Cache-Control": "no-store"}
# An answer about a finished day rarely changes; "usual" moves once a day.
SETTLED = {"Cache-Control": "public, max-age=3600"}
BRIEF = {"Cache-Control": "public, max-age=300"}
UNAVAILABLE = (
    "The checker cannot reach its database just now. It may be waking up: try again in a minute."
)
# Seconds a client is asked to wait when the database cannot be reached: the
# free database takes about this long to wake. A "busy" 503 asks for
# BUSY_SECONDS, since a full set of slots clears in a few seconds.
WAKE_SECONDS = 30
# Never limited: the host's health check and the keep-awake pings ask for
# /live, the style sheet and picture are fixed bytes, and browsers ask for a
# favicon on their own (a 404 that reads nothing).
FREE_PATHS = ("/live", "/style.css", SHARE_IMAGE, "/favicon.ico")


class Unavailable(Exception):
    """The database cannot be reached or did not answer in time."""


class TooBusy(Unavailable):
    """Every database slot stayed taken for the whole wait (D82)."""


def _down(exc: Unavailable) -> tuple[str, str, dict[str, str]]:
    """The code, message and headers of a 503 for this failure."""
    if isinstance(exc, TooBusy):
        return "busy", BUSY, {**NO_STORE, "Retry-After": str(BUSY_SECONDS)}
    return "unavailable", UNAVAILABLE, {**NO_STORE, "Retry-After": str(WAKE_SECONDS)}


Failure = Refused | AskedTimeError | Unavailable


def failure(exc: Failure) -> tuple[int, dict[str, object], dict[str, str]]:
    """The status, detail and headers of the API's answer to a question it will not
    or cannot answer. The /mcp tools give the same detail as a tool error."""
    if isinstance(exc, Unavailable):
        code, text, headers = _down(exc)
        return 503, {"code": code, "message": text}, headers
    detail: dict[str, object] = {"code": exc.code, "message": exc.message}
    if isinstance(exc, AskedTimeError):
        if exc.readings:
            detail["readings"] = [london(r).isoformat(timespec="minutes") for r in exc.readings]
        return 422, detail, BRIEF
    return exc.status, detail, BRIEF


def _failed(exc: Failure) -> JSONResponse:
    status, detail, headers = failure(exc)
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def utc_now() -> datetime:
    return datetime.now(UTC)


class Database:
    """The store, read one short read-only transaction at a time.

    reading() blocks its thread: it may wait up to LATE_DB_WAIT_SECONDS for a
    slot, then connects with a blocking driver. Sync routes run in the thread
    pool, which is fine. Async code, such as a tool handler, must call it
    through starlette.concurrency.run_in_threadpool (or anyio.to_thread.run_sync),
    never on the event loop, or every request stalls behind it, /live included.
    """

    def __init__(
        self,
        conninfo: str | None,
        *,
        retry_delay: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        slots: Slots | None = None,
    ) -> None:
        self.conninfo = conninfo
        self.retry_delay = retry_delay
        self.sleep = sleep
        # Shared by every reader, routes and tools alike, so connections stay few.
        self.slots = Slots() if slots is None else slots

    def _connect(self) -> Conn:
        if not self.conninfo:
            raise Unavailable("no database configured")
        # The free database sleeps when idle, so the first connection after a
        # quiet spell can fail while it wakes: try once more.
        try:
            return connect(self.conninfo, autocommit=True)
        except psycopg.OperationalError:
            self.sleep(self.retry_delay)
        except psycopg.Error as exc:  # a malformed address: retrying cannot help
            raise Unavailable(type(exc).__name__) from exc
        try:
            return connect(self.conninfo, autocommit=True)
        except psycopg.Error as exc:
            raise Unavailable(type(exc).__name__) from exc

    @contextmanager
    def reading(self) -> Iterator[Conn]:
        if not self.slots.acquire():
            raise TooBusy("every database slot is taken")
        try:
            conn = self._connect()
            try:
                with conn.transaction():
                    conn.execute("set transaction read only")
                    conn.execute(f"set local statement_timeout = '{STATEMENT_TIMEOUT}'")
                    yield conn
            except psycopg.Error as exc:
                raise Unavailable(type(exc).__name__) from exc
            finally:
                conn.close()
        finally:
            self.slots.release()


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _day(day: date | None) -> str | None:
    return None if day is None else day.isoformat()


def _minutes(span: timedelta | None) -> float | None:
    return None if span is None else round(span.total_seconds() / 60, 1)


def station_json(station: StationInfo) -> dict[str, object]:
    return {
        "id": station.station_id,
        "name": station.name,
        "is_terminus": station.is_terminus,
        "line_order": station.line_order,
    }


def _said(said: Said, *, outlook: bool) -> dict[str, object]:
    fields: dict[str, object] = {
        "from": _iso(said.starts_at),
        "to": _iso(said.ends_at),
        "status": said.status,
        "reason": said.reason,
    }
    if outlook:
        fields["cause"] = said.cause
    fields["planned"] = said.is_planned
    return fields


def answer_json(result: Answer, *, outlook: bool = True) -> dict[str, object]:
    """The API's answer. Without the outlook (ADR-023 not yet accepted), it has no
    cause on what TfL said and no refund field, as D81 settled it."""
    refund = result.refund
    body: dict[str, object] = {
        "line": result.line_id,
        "line_name": result.line_name,
        "from": {"id": result.from_station.station_id, "name": result.from_station.name},
        "to": {"id": result.to_station.station_id, "name": result.to_station.name},
        "asked_at": _iso(result.asked_at),
        "asked_at_london": london(result.asked_at).isoformat(timespec="minutes"),
        "verdict": result.verdict,
        "reason": result.reason,
        "message": message(result),
        "took_minutes": _minutes(result.took),
        "usual_minutes": _minutes(result.usual),
        "compared_days": result.compared_days,
        "late_minutes": result.late_minutes,
        "arrived_at": _iso(result.arrived_at),
        "tfl_said": [_said(s, outlook=outlook) for s in result.tfl_said],
        "status_not_recorded": result.status_not_recorded,
        "strike_day": result.strike_day,
        "data_to": _day(result.data_to),
    }
    if outlook:
        # Only for a trip 15 minutes or more longer than usual; never a decision.
        body["refund"] = (
            None
            if refund is None
            else {
                "outlook": refund.outlook,
                "because": refund.because,
                "refund_minutes": refund.refund_minutes,
            }
        )
    return body


def without_outlook(result: Answer) -> Answer:
    """The answer as D81 settled it: no cause on what TfL said, and no refund outlook."""
    return replace(
        result, refund=None, tfl_said=tuple(replace(s, cause=None) for s in result.tfl_said)
    )


def _cache_for(result: Answer) -> dict[str, str]:
    return BRIEF if result.verdict == "not_known" else SETTLED


def lines_json(found: Sequence[LineInfo]) -> dict[str, object]:
    return {
        "lines": [
            {
                "id": f.line_id,
                "name": f.name,
                "label": f.label,
                "refund_minutes": f.refund_minutes,
            }
            for f in found
        ]
    }


def stations_json(line_id: str, found: Sequence[StationInfo]) -> dict[str, object]:
    return {"line": line_id, "stations": [station_json(s) for s in found]}


# Turns what a caller typed for a station into the line's station id, or refuses.
Resolve = Callable[[Sequence[StationInfo], str], str]


@dataclass(frozen=True)
class Checker:
    """The API's code path: the routes and the /mcp tools (ADR-024) both call it, so
    both answer only for the shown lines, drop the outlook while it is off, and
    refuse the same questions in the same words."""

    db: Database
    now: Callable[[], datetime]
    shown: frozenset[str]
    outlook: bool

    def settled(self, result: Answer) -> Answer:
        return result if self.outlook else without_outlook(result)

    def shown_lines(self) -> list[LineInfo]:
        with self.db.reading() as conn:
            return lines(conn, self.shown)

    def stations(self, line_id: str) -> list[StationInfo]:
        with self.db.reading() as conn:
            line_info(conn, line_id, self.shown)
            return line_stations(conn, line_id)

    def trip(
        self, line_id: str, from_id: str, to_id: str, at: str, *, resolve: Resolve | None = None
    ) -> Answer:
        """The answer to one question. With `resolve`, the stations are first looked up
        on the line, in the same transaction, so a name costs no second connection."""
        asked_at = parse_asked_at(at)
        with self.db.reading() as conn:
            if resolve is not None:
                line_info(conn, line_id, self.shown)
                found = line_stations(conn, line_id)
                from_id, to_id = resolve(found, from_id), resolve(found, to_id)
            result = answer(
                conn, line_id, from_id, to_id, asked_at, now=self.now(), shown=self.shown
            )
        return self.settled(result)

    def trip_json(self, result: Answer) -> dict[str, object]:
        return answer_json(result, outlook=self.outlook)


def _first_line(ids: Sequence[str]) -> str | None:
    """The line the page opens on: the first in CHECKER_LINES order (the Central first,
    the line with the longest record), not the first by name."""
    return next((line for line in CHECKER_LINES if line in ids), ids[0] if ids else None)


def shown_lines(environ: Mapping[str, str] | None = None) -> frozenset[str]:
    """The lines the page and API answer for: LATE_SHOWN_LINES (comma-separated), else SHOWN_LINES.

    The nightly load fills every line in CHECKER_LINES, so a line's days are
    ready the moment its incident check is written up and it is listed here.
    """
    env = os.environ if environ is None else environ
    listed = [line.strip() for line in env.get("LATE_SHOWN_LINES", "").split(",") if line.strip()]
    return frozenset(listed or SHOWN_LINES)


def refund_outlook_shown(environ: Mapping[str, str] | None = None) -> bool:
    """Whether answers carry the cause and the refund outlook: LATE_REFUND_OUTLOOK
    (1 or 0), else SHOW_REFUND_OUTLOOK. Off, the page keeps D81's refund note."""
    env = os.environ if environ is None else environ
    value = env.get("LATE_REFUND_OUTLOOK", "").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    return SHOW_REFUND_OUTLOOK


def create_app(
    conninfo: str | None,
    *,
    now: Callable[[], datetime] = utc_now,
    retry_delay: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    shown: Collection[str] | None = None,
    outlook: bool | None = None,
    limiter: Limiter | None = None,
    mcp: bool | None = None,
    mcp_hosts: Sequence[str] | None = None,
) -> FastAPI:
    limiter = Limiter(Settings.from_env()) if limiter is None else limiter
    db = Database(conninfo, retry_delay=retry_delay, sleep=sleep, slots=limiter.slots)
    checker = Checker(
        db=db,
        now=now,
        shown=shown_lines() if shown is None else frozenset(shown),
        outlook=refund_outlook_shown() if outlook is None else outlook,
    )
    shown, settled = checker.shown, checker.settled

    # Imported here: mcp_server builds on the Checker above.
    from mtd_late import mcp_server

    endpoint = None
    if mcp_server.enabled() if mcp is None else mcp:
        endpoint = mcp_server.Endpoint(
            checker, mcp_server.allowed_hosts() if mcp_hosts is None else mcp_hosts
        )

    # No generated docs: they would load script from elsewhere.
    app = FastAPI(
        title="Was my train really late?",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=None if endpoint is None else endpoint.lifespan,
    )
    # For code mounted later (the /mcp tools): the same limits and the same slots.
    app.state.limiter, app.state.db, app.state.mcp = limiter, db, endpoint
    if endpoint is not None:
        app.router.routes.append(endpoint.route)

    def refused_page(text: str) -> str:
        return render(now=now(), problem=Problem(text))

    # Added first, so it runs inside the headers and log below: a refusal still
    # carries the security headers and gets its log line.
    app.add_middleware(LimitMiddleware, limiter=limiter, free=FREE_PATHS, page=refused_page)

    @app.middleware("http")
    async def headers_and_log(request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        route = request.scope.get("route")
        state = request.scope.get("state", {})
        log.info(
            json.dumps(
                {
                    "event": "request",
                    "route": getattr(route, "path", "unmatched"),
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - started) * 1000),
                    "verdict": state.get("verdict"),
                    # A header name or "peer", never the address itself (D82).
                    "client_source": state.get("client_source"),
                    "limited": state.get("limited"),
                }
            )
        )
        return response

    # For the host's health check: the process answers, without waking the
    # database (which may be asleep or out of free compute).
    # Async, so it never waits behind database work in the thread pool.
    @app.get("/live")
    async def live() -> JSONResponse:
        return JSONResponse({"status": "ok"}, headers=NO_STORE)

    # For people: the database answers, through a user that can only read,
    # and the last day loaded for each line.
    @app.get("/health")
    def health() -> JSONResponse:
        try:
            with db.reading() as conn:
                more = can_do_more_than_read(conn)
                rows = conn.execute(
                    "select line_id, max(london_date) from load_run group by line_id order by 1"
                ).fetchall()
        except Unavailable as exc:
            code, _, headers = _down(exc)
            return JSONResponse(
                {
                    "status": "unavailable",
                    "database": "busy" if code == "busy" else "unreachable",
                },
                status_code=503,
                headers=headers,
            )
        if more is not False:
            return JSONResponse(
                {
                    "status": "unsafe",
                    "database": "ok",
                    "detail": "The service's database user can do more than read "
                    "(docs/runbook.md, Late-trip checker).",
                },
                status_code=503,
                headers=NO_STORE,
            )
        return JSONResponse(
            {
                "status": "ok",
                "database": "ok",
                "last_day_loaded": {str(r[0]): r[1].isoformat() for r in rows},
            },
            headers=NO_STORE,
        )

    @app.get("/lines")
    def line_list() -> JSONResponse:
        try:
            found = checker.shown_lines()
        except Unavailable as exc:
            return _failed(exc)
        return JSONResponse(lines_json(found), headers=BRIEF)

    @app.get("/lines/{line_id}/stations")
    def stations(line_id: Annotated[str, Path(max_length=40)]) -> JSONResponse:
        try:
            found = checker.stations(line_id)
        except (Refused, Unavailable) as exc:
            return _failed(exc)
        return JSONResponse(stations_json(line_id, found), headers=SETTLED)

    @app.get("/trips")
    def trips(
        request: Request,
        line: Annotated[str, Query(max_length=40)],
        from_id: Annotated[str, Query(alias="from", max_length=40)],
        to: Annotated[str, Query(max_length=40)],
        at: Annotated[str, Query(max_length=40)],
    ) -> JSONResponse:
        try:
            result = checker.trip(line, from_id, to, at)
        except (AskedTimeError, Refused, Unavailable) as exc:
            return _failed(exc)
        request.state.verdict = result.verdict
        return JSONResponse(checker.trip_json(result), headers=_cache_for(result))

    @app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    def index(
        request: Request,
        line: Annotated[str | None, Query(max_length=40)] = None,
        from_id: Annotated[str | None, Query(alias="from", max_length=40)] = None,
        to: Annotated[str | None, Query(max_length=40)] = None,
        at: Annotated[str | None, Query(max_length=40)] = None,
    ) -> HTMLResponse:
        moment = now()
        from_id, to, at = from_id or None, to or None, at or None
        loaded: list[LineInfo] = []
        line_id: str | None = None
        found: Sequence[StationInfo] = ()
        result: Answer | None = None
        problem: Problem | None = None
        status, headers = 200, BRIEF
        try:
            with db.reading() as conn:
                loaded = lines(conn, shown)
                ids = [found_line.line_id for found_line in loaded]
                line_id = line if line in ids else _first_line(ids)
                if line_id is not None:
                    found = line_stations(conn, line_id)
                if from_id and to and at:
                    try:
                        asked_at = parse_asked_at(at)
                        result = settled(
                            answer(
                                conn,
                                line or line_id or "",
                                from_id,
                                to,
                                asked_at,
                                now=moment,
                                shown=shown,
                            )
                        )
                    except AskedTimeError as exc:
                        status, problem = 422, Problem(exc.message, exc.readings)
                    except Refused as exc:
                        status, problem = exc.status, Problem(exc.message)
                    else:
                        headers = _cache_for(result)
                        request.state.verdict = result.verdict
                elif from_id or to or at:
                    problem = Problem("Pick both stations and a time.")
        except Unavailable as exc:
            _, text, headers = _down(exc)
            status, result, problem = 503, None, Problem(text)
        if not loaded and problem is None:
            # The first load changes this page, so a cached copy would hide it.
            headers = NO_STORE
        html = render(
            now=moment,
            lines=loaded,
            line_id=line_id,
            stations=found,
            from_id=from_id,
            to_id=to,
            at=at,
            result=result,
            problem=problem,
        )
        return HTMLResponse(html, status_code=status, headers=headers)

    # HEAD too: some link-preview fetchers check the picture before getting it.
    @app.api_route(SHARE_IMAGE, methods=["GET", "HEAD"])
    async def share_image() -> Response:
        return Response(
            SHARE_PNG, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"}
        )

    @app.get("/style.css")
    async def style() -> Response:
        return Response(
            STYLE, media_type="text/css", headers={"Cache-Control": "public, max-age=86400"}
        )

    return app
