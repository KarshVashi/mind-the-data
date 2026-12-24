"""Shared helpers for the load, sample and labels tests."""

import hashlib
import uuid
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.rows import TupleRow

Conn = psycopg.Connection[TupleRow]

# Derived from the first text of each recorded incident in
# tests/fixtures/marts/incidents.json (4 to 14 November), not a prod fetch.
TEXTS = Path(__file__).resolve().parents[1] / "fixtures" / "review" / "reason_texts.csv"


def key(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def snapshot(conn: Conn) -> dict[str, list[tuple[object, ...]]]:
    """Every row the loader can touch, in a fixed order."""
    queries = {
        "cause": "select * from cause order by cause",
        "reason": "select * from reason order by reason_key",
        "prediction": "select * from prediction order by judge, reason_key",
        "decision": "select * from decision order by decision_id",
    }
    return {table: conn.execute(query).fetchall() for table, query in queries.items()}


def answer(
    conn: Conn,
    text: str,
    cause: str,
    *,
    pass_: int = 1,
    note: str | None = None,
    supersedes: uuid.UUID | None = None,
    decided_at: datetime | None = None,
) -> uuid.UUID:
    decision_id = uuid.uuid4()
    conn.execute(
        "insert into decision (decision_id, reason_key, pass, cause, note, supersedes, decided_at)"
        " values (%s, md5(%s), %s, %s, %s, %s, coalesce(%s, now()))",
        (decision_id, text, pass_, cause, note, supersedes, decided_at),
    )
    return decision_id


def sampled(conn: Conn) -> dict[str, tuple[str, int]]:
    rows = conn.execute(
        "select reason_text, sample_cause, sample_of from reason where sample_cause is not null"
    ).fetchall()
    return {str(text): (str(cause), int(size)) for text, cause, size in rows}
