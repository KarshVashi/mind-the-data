"""The review desk API: the only way into the review database (ADR-021).

It serves one text at a time without the rule's answer, stores the owner's
answer, and turns a write the database refuses into a plain error. The rules
on answers live in the database (migrations/0001_schema.sql); this module
only maps a refusal to a status code, and never passes on database text.

It listens on 127.0.0.1 only, refuses a request for any other Host (400)
and a write from any other Origin (403), and sets no CORS headers.
"""

import json
import logging
import time
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from psycopg import errors
from psycopg.rows import TupleRow
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from mtd_review import db

PAGE = Path(__file__).parent / "page.html"
BANNED = frozenset({"Cc", "Cf", "Zl", "Zp"})
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
# D80: the second pass reads the first 30 sampled texts in this order.
SECOND_PASS = {"salt": "d80-2", "size": 30}

log = logging.getLogger(__name__)
Conn = psycopg.Connection[TupleRow]


class NewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: uuid.UUID
    # Strict, so "1" and true are refused rather than read as 1.
    decision_pass: Annotated[StrictInt, Field(ge=1, le=2)]
    cause: str
    note: str | None = None
    supersedes: uuid.UUID | None = None

    @field_validator("note")
    @classmethod
    def no_control_characters(cls, note: str | None) -> str | None:
        # Cf, Zl and Zp too: bidi overrides, zero-width and line separators.
        if note is not None and any(unicodedata.category(ch) in BANNED for ch in note):
            raise ValueError("the note has control characters")
        return note


# Constraint names in 0001_schema.sql, and what each refusal means to the reader.
REFUSALS: dict[str, tuple[int, str]] = {
    "decision_one_first_answer": (409, "this text already has an answer in this pass"),
    "decision_supersedes_key": (409, "the answer being replaced has been replaced already"),
    "decision_replaces_same_text_pass": (
        409,
        "the answer being replaced is not an answer to this text in this pass",
    ),
    "decision_cause_fkey": (422, "unknown cause"),
    "decision_reason_key_fkey": (404, "unknown text"),
    "decision_note_not_blank": (422, "the note is blank"),
    "decision_replacement_has_note": (422, "a changed answer needs a note"),
    "decision_other_cause_has_note": (422, "Other named cause needs a note"),
    "decision_not_own_replacement": (422, "an answer cannot replace itself"),
}

DECISION_COLUMNS = "decision_id, reason_key, pass, cause, note, supersedes, decided_at"


def _decision(row: tuple[Any, ...]) -> dict[str, Any]:
    decision_id, reason_key, pass_, cause, note, supersedes, decided_at = row
    return {
        "decision_id": str(decision_id),
        "reason_key": reason_key,
        "decision_pass": pass_,
        "cause": cause,
        "note": note,
        "supersedes": str(supersedes) if supersedes else None,
        "decided_at": decided_at.isoformat(),
    }


def _log_request(request: Request, status: int, started: float) -> None:
    # The path holds at most a text's key; never the text or the note.
    log.info(
        "request",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status": status,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )


def _local_host(host: str) -> bool:
    return host.rsplit(":", 1)[0] in LOCAL_HOSTS if host else False


def create_app(conninfo: str, *, judge: str, docs: bool = False) -> FastAPI:
    """The desk over one database. ``judge`` is the rules in this checkout (rule.judge())."""
    app = FastAPI(
        title="mtd-review",
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )

    def connect() -> Conn:
        return db.connect(conninfo, autocommit=True)

    @app.middleware("http")
    async def local_only(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        response: Response
        if not _local_host(host):
            response = JSONResponse({"detail": "not a local host"}, status_code=400)
        elif (
            request.method not in ("GET", "HEAD")
            and origin is not None
            and origin != f"http://{host}"
        ):
            response = JSONResponse({"detail": "writes only from this page"}, status_code=403)
        else:
            try:
                response = await call_next(request)
            except Exception:
                _log_request(request, 500, started)
                raise
        # Another site must not frame the page and click its buttons.
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        _log_request(request, response.status_code, started)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        # Field and problem only: the default also echoes the input back.
        problems = [
            {"field": ".".join(str(part) for part in e["loc"][1:]), "problem": e["msg"]}
            for e in error.errors()
        ]
        return JSONResponse({"detail": problems}, status_code=422)

    @app.exception_handler(psycopg.Error)
    async def database_error(request: Request, error: psycopg.Error) -> JSONResponse:
        return JSONResponse({"detail": "the database refused or failed"}, status_code=500)

    @app.get("/health")
    def health() -> dict[str, str]:
        with connect() as conn:
            conn.execute("select 1")
        return {"status": "ok"}

    @app.get("/queue")
    def queue(
        set_: Annotated[Literal["sample", "gaps"], Query(alias="set")] = "sample",
        pass_: Annotated[int, Query(alias="pass", ge=1, le=2)] = 1,
        limit: Annotated[int, Query(ge=1, le=50)] = 1,
    ) -> dict[str, Any]:
        """Undecided texts. Never the rule's answer, nor anything that gives it away."""
        with connect() as conn:
            if set_ == "sample":
                params = {**SECOND_PASS, "pass": pass_, "limit": limit}
                rows = conn.execute(SAMPLE_QUEUE, params).fetchall()
            else:
                if pass_ != 1:
                    raise HTTPException(422, "the second pass reads sampled texts only")
                if _one(conn, UNFINISHED_SAMPLE, ())[0]:
                    # Being on the gaps list gives the rule's answer away.
                    raise HTTPException(409, "gaps come once the whole sample is answered")
                if not conn.execute(HAS_JUDGE, (judge,)).fetchone():
                    # Or an empty list would read as "no gaps left".
                    raise HTTPException(409, f"no rule answers for {judge}: run make review-load")
                rows = conn.execute(GAPS_QUEUE, {"judge": judge, "limit": limit}).fetchall()
        items = [
            {"reason_key": k, "reason_text": t, "line_ids": lines, "minutes": m}
            for k, t, lines, m in rows
        ]
        return {"set": set_, "pass": pass_, "items": items}

    @app.post("/reasons/{reason_key}/decisions", status_code=201)
    def add_decision(reason_key: str, new: NewDecision, response: Response) -> dict[str, Any]:
        with connect() as conn:
            known = conn.execute("select 1 from reason where reason_key = %s", (reason_key,))
            if known.fetchone() is None:
                raise HTTPException(404, "unknown text")
            stored = _insert(conn, reason_key, new)
            if stored is None:
                stored = _replayed(conn, reason_key, new)
                response.status_code = 200
        return _decision(stored)

    @app.get("/reasons/{reason_key}")
    def reason(reason_key: str) -> dict[str, Any]:
        with connect() as conn:
            found = conn.execute(
                "select reason_text, line_ids, minutes, first_seen, last_seen,"
                " sample_cause, sample_of from reason where reason_key = %s",
                (reason_key,),
            ).fetchone()
            if found is None:
                raise HTTPException(404, "unknown text")
            decisions = conn.execute(
                f"select {DECISION_COLUMNS} from decision where reason_key = %s"
                " order by pass, decided_at, decision_id",
                (reason_key,),
            ).fetchall()
            rules = conn.execute(
                "select judge, cause from prediction where reason_key = %s order by judge",
                (reason_key,),
            ).fetchall()
        text, lines, minutes, first_seen, last_seen, sample_cause, sample_of = found
        out: dict[str, Any] = {
            "reason_key": reason_key,
            "reason_text": text,
            "line_ids": lines,
            "minutes": minutes,
            "first_seen": first_seen.isoformat(),
            "last_seen": last_seen.isoformat(),
            "decisions": [_decision(row) for row in decisions],
        }
        if decisions:
            out["sample_cause"] = sample_cause
            out["sample_of"] = sample_of
            out["rules"] = [{"judge": j, "cause": c} for j, c in rules]
        return out

    @app.get("/agreement")
    def agreement(judge_: Annotated[str | None, Query(alias="judge")] = None) -> dict[str, Any]:
        """Per cause the judge gave: sampled texts answered, and how many it got right."""
        chosen = judge_ or judge
        with connect() as conn:
            if not conn.execute(HAS_JUDGE, (chosen,)).fetchone():
                raise HTTPException(404, "unknown judge")
            rows = conn.execute(AGREEMENT, (chosen,)).fetchall()
        causes = [{"cause": c, "read": read, "agreed": agreed} for c, read, agreed in rows]
        return {"judge": chosen, "causes": causes}

    @app.get("/", response_class=HTMLResponse)
    def page() -> str:
        with connect() as conn:
            causes = [c for (c,) in conn.execute(CAUSES).fetchall()]
        # Escaped so no cause can close the script element it sits in.
        listed = json.dumps(causes).replace("<", "\\u003c")
        return PAGE.read_text(encoding="utf-8").replace("[/*CAUSES*/]", listed)

    return app


def _insert(conn: Conn, reason_key: str, new: NewDecision) -> tuple[Any, ...] | None:
    """The stored answer, or None when this decision_id is stored already."""
    try:
        return conn.execute(
            "insert into decision (decision_id, reason_key, pass, cause, note, supersedes)"
            " values (%s, %s, %s, %s, %s, %s)"
            # A replayed request: compared with the stored one by the caller.
            f" on conflict (decision_id) do nothing returning {DECISION_COLUMNS}",
            (new.decision_id, reason_key, new.decision_pass, new.cause, new.note, new.supersedes),
        ).fetchone()
    except (errors.UniqueViolation, errors.ForeignKeyViolation, errors.CheckViolation) as refused:
        # The same request sent twice at once: the second can pass the
        # on-conflict check before the first commits, then trip another
        # unique index. A stored row with this id makes it a replay.
        if conn.execute(
            "select 1 from decision where decision_id = %s", (new.decision_id,)
        ).fetchone():
            return None
        # A text with an answer already gets 409 even if the cause is also
        # unknown: the unique index is checked before the foreign key.
        status, message = REFUSALS.get(
            refused.diag.constraint_name or "", (409, "the database refused this answer")
        )
        raise HTTPException(status, message) from None


def _one(conn: Conn, query: str, params: tuple[Any, ...]) -> tuple[Any, ...]:
    row = conn.execute(query, params).fetchone()
    if row is None:
        raise RuntimeError("expected a row")
    return row


def _replayed(conn: Conn, reason_key: str, new: NewDecision) -> tuple[Any, ...]:
    """The stored answer with this id, if the request is the same; otherwise a 409."""
    stored = _one(
        conn, f"select {DECISION_COLUMNS} from decision where decision_id = %s", (new.decision_id,)
    )
    sent = (reason_key, new.decision_pass, new.cause, new.note, new.supersedes)
    if tuple(stored[1:6]) != sent:
        raise HTTPException(409, "this decision_id is stored with a different answer")
    return tuple(stored)


# Sampled texts with no answer in this pass, in md5 order (reason_key is the
# text's md5), so causes come mixed. The second pass is D80's first 30.
SAMPLE_QUEUE = """
with sampled as (
    select reason_key, reason_text, line_ids, minutes
    from reason
    where sample_cause is not null
    order by case when %(pass)s = 2 then md5(%(salt)s || reason_key) end collate "C",
        reason_key collate "C"
    limit case when %(pass)s = 2 then %(size)s end
)
select s.reason_key, s.reason_text, s.line_ids, s.minutes
from sampled as s
where not exists (
    select 1 from decision as d where d.reason_key = s.reason_key and d.pass = %(pass)s
)
    -- A second answer is compared with the first, so it needs one.
    and (%(pass)s = 1 or exists (
        select 1 from decision as d where d.reason_key = s.reason_key and d.pass = 1
    ))
order by case when %(pass)s = 2 then md5(%(salt)s || s.reason_key) end collate "C",
    s.reason_key collate "C"
limit %(limit)s
"""

# No sample at all counts as unfinished: a gap read now might be drawn later.
UNFINISHED_SAMPLE = """
select not exists (select 1 from reason where sample_cause is not null)
    or exists (
        select 1 from reason as r
        where r.sample_cause is not null
            and not exists (
                select 1 from decision as d where d.reason_key = r.reason_key and d.pass = 1
            )
    )
"""

GAPS_QUEUE = """
select r.reason_key, r.reason_text, r.line_ids, r.minutes
from reason as r
inner join prediction as p on p.reason_key = r.reason_key and p.judge = %(judge)s
where p.cause = 'No cause given'
    and not exists (select 1 from decision as d where d.reason_key = r.reason_key and d.pass = 1)
order by r.minutes desc, r.reason_key collate "C"
limit %(limit)s
"""

# D80: sampled texts only, current first-pass answers.
AGREEMENT = """
select p.cause, count(*) as read, count(*) filter (where d.cause = p.cause) as agreed
from current_decision as d
inner join reason as r on r.reason_key = d.reason_key
inner join prediction as p on p.reason_key = d.reason_key and p.judge = %s
where d.pass = 1 and r.sample_cause is not null
group by p.cause
order by p.cause
"""

HAS_JUDGE = "select 1 from prediction where judge = %s limit 1"

CAUSES = """
select cause from cause
order by in_rule desc, cause = 'Other named cause', cause = 'No cause given', cause
"""
