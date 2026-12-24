"""Save the answers to review/labels/disruption_causes.csv, and restore them from it.

The CSV is the record (ADR-021): it can rebuild the database, and saving
again gives the same bytes. It has one row per answer, replaced ones
included, and one row for each sampled text with no answer yet, so a rebuild
keeps the whole frozen sample. decided_at is in UTC whatever the laptop's
zone; first_seen and last_seen are London dates, as the fetch gives them.
"""

import argparse
import csv
import io
import os
import sys
import tempfile
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
from psycopg.rows import TupleRow

from mtd_review.rule import REPO_ROOT, normalise
from mtd_review.sample import PER_GROUP

LABELS = REPO_ROOT / "review" / "labels" / "disruption_causes.csv"
COLUMNS = (
    "reason_text",
    "line_ids",
    "minutes",
    "first_seen",
    "last_seen",
    "sample_cause",
    "sample_of",
    "decision_id",
    "pass",
    "cause",
    "note",
    "supersedes",
    "decided_at",
)

Conn = psycopg.Connection[TupleRow]


class LabelsConflict(ValueError):
    """The saved labels disagree with what the database already holds."""


class SaveRefused(RuntimeError):
    """Saving would drop answers or sampled texts the saved file already holds."""


@dataclass(frozen=True)
class Decision:
    decision_id: uuid.UUID
    pass_: int
    cause: str
    note: str | None
    supersedes: uuid.UUID | None
    decided_at: datetime


@dataclass(frozen=True)
class Label:
    reason_text: str
    line_ids: str
    minutes: int
    first_seen: date
    last_seen: date
    sample_cause: str | None
    sample_of: int | None
    decision: Decision | None


SAVE_QUERY = """
select
    r.reason_text, r.line_ids, r.minutes, r.first_seen, r.last_seen,
    r.sample_cause, r.sample_of,
    d.decision_id, d.pass, d.cause, d.note, d.supersedes, d.decided_at
from reason as r
left join decision as d on d.reason_key = r.reason_key
where d.decision_id is not null or r.sample_cause is not null
-- The C collation, so the order does not depend on the machine.
order by r.reason_key collate "C", d.pass, d.decided_at, d.decision_id
"""


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def render(rows: Iterable[Sequence[object]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows([_cell(value) for value in row] for row in rows)
    return out.getvalue()


def save(conn: Conn, path: Path = LABELS, *, force: bool = False) -> int:
    """Write every answer and every sampled text. Returns the number of rows.

    The file is the record, so a database that lacks some of what it holds
    (an empty or trial one, say) may not overwrite it unless forced.
    """
    with conn.transaction():
        # Rendering converts to UTC anyway; this keeps the session from
        # depending on the laptop's zone too.
        conn.execute("set local time zone 'UTC'")
        rows = conn.execute(SAVE_QUERY).fetchall()
    if path.exists() and not force:
        _check_nothing_dropped(read(path), rows)
    _write_atomically(path, render(rows))
    return len(rows)


def _check_nothing_dropped(saved: list[Label], rows: Sequence[Sequence[object]]) -> None:
    ids = {str(row[7]) for row in rows if row[7] is not None}
    sampled = {str(row[0]) for row in rows if row[5] is not None}
    lost_answers = [str(x.decision.decision_id) for x in saved if x.decision]
    lost = [i for i in lost_answers if i not in ids]
    lost_texts = {x.reason_text for x in saved if x.sample_cause} - sampled
    if lost or lost_texts:
        raise SaveRefused(
            f"the database lacks {len(lost)} saved answers and {len(lost_texts)} sampled texts"
            " in the file; run make review-load first, or pass --force"
        )


def _write_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", newline="", encoding="utf-8") as file:
            file.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _optional(value: str) -> str | None:
    return value if value != "" else None


def _parse(row: dict[str, str], line: int) -> Label:
    try:
        decision: Decision | None = None
        decision_fields = ("decision_id", "pass", "cause", "decided_at")
        if any(row[name] for name in decision_fields):
            if not all(row[name] for name in decision_fields):
                raise ValueError("an answer needs decision_id, pass, cause and decided_at")
            decided_at = datetime.fromisoformat(row["decided_at"])
            if decided_at.utcoffset() is None:
                raise ValueError("decided_at has no time zone")
            supersedes = _optional(row["supersedes"])
            decision = Decision(
                decision_id=uuid.UUID(row["decision_id"]),
                pass_=int(row["pass"]),
                cause=row["cause"],
                note=_optional(row["note"]),
                supersedes=uuid.UUID(supersedes) if supersedes else None,
                decided_at=decided_at,
            )
        elif row["note"] or row["supersedes"]:
            raise ValueError("note or supersedes without an answer")
        sample_of = _optional(row["sample_of"])
        label = Label(
            reason_text=row["reason_text"],
            line_ids=row["line_ids"],
            minutes=int(row["minutes"]),
            first_seen=date.fromisoformat(row["first_seen"]),
            last_seen=date.fromisoformat(row["last_seen"]),
            sample_cause=_optional(row["sample_cause"]),
            sample_of=int(sample_of) if sample_of else None,
            decision=decision,
        )
    except (KeyError, ValueError) as error:
        raise ValueError(f"line {line}: {error}") from error
    if not label.reason_text:
        raise ValueError(f"line {line}: empty reason_text")
    if normalise(label.reason_text) != label.reason_text:
        raise ValueError(f"line {line}: reason_text is not normalised as int_status_causes does")
    if label.decision is None and label.sample_cause is None:
        raise ValueError(f"line {line}: neither an answer nor a sampled text")
    return label


def read(path: Path) -> list[Label]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"{path}: columns must be {', '.join(COLUMNS)}")
        labels = [_parse(row, reader.line_num) for row in reader]
    _check_sample(labels)
    return labels


def _check_sample(labels: Sequence[Label]) -> None:
    """A whole sample or none: each group keeps one size and all its drawn texts."""
    groups: dict[str, tuple[set[int], set[str]]] = {}
    for label in labels:
        if label.sample_cause is None or label.sample_of is None:
            continue
        sizes, texts = groups.setdefault(label.sample_cause, (set(), set()))
        sizes.add(label.sample_of)
        texts.add(label.reason_text)
    for cause, (sizes, texts) in groups.items():
        if len(sizes) != 1 or len(texts) != min(next(iter(sizes)), PER_GROUP):
            raise ValueError(f"the saved sample for {cause!r} is incomplete or inconsistent")


def causes_named(labels: Iterable[Label]) -> set[str]:
    named = {label.sample_cause for label in labels if label.sample_cause}
    named |= {label.decision.cause for label in labels if label.decision}
    return named


def _in_dependency_order(decisions: list[tuple[str, Decision]]) -> list[tuple[str, Decision]]:
    """Answers before the answers that replace them, whatever their times say."""
    pending = list(decisions)
    ordered: list[tuple[str, Decision]] = []
    placed: set[uuid.UUID] = set()
    in_file = {decision.decision_id for _, decision in decisions}
    while pending:
        ready = [
            item
            for item in pending
            if item[1].supersedes is None
            or item[1].supersedes in placed
            or item[1].supersedes not in in_file
        ]
        if not ready:
            raise ValueError("the saved answers replace each other in a loop")
        ordered += ready
        placed |= {decision.decision_id for _, decision in ready}
        pending = [item for item in pending if item[1].decision_id not in placed]
    return ordered


def restore(conn: Conn, labels: Sequence[Label]) -> int:
    """Add the saved texts, sample and answers. Returns the number of answers added.

    Runs inside the caller's transaction. A text already loaded keeps its
    counts (the fetched file is newer). The saved sample is filled in only
    when the database has none; a database with a sample must hold the same
    one, so two draws can never be mixed. A saved answer that clashes with a
    stored one is a conflict.
    """
    texts: dict[str, Label] = {}
    for label in labels:
        first = texts.setdefault(label.reason_text, label)
        if (first.sample_cause, first.sample_of) != (label.sample_cause, label.sample_of):
            raise ValueError(f"rows for one text disagree on its sample: {label.reason_text!r}")
    for label in texts.values():
        conn.execute(
            "insert into reason (reason_text, line_ids, minutes, first_seen, last_seen)"
            " values (%s, %s, %s, %s, %s) on conflict (reason_key) do nothing",
            (label.reason_text, label.line_ids, label.minutes, label.first_seen, label.last_seen),
        )
    saved_sample = {
        (label.reason_text, label.sample_cause, label.sample_of)
        for label in texts.values()
        if label.sample_cause is not None
    }
    stored_sample = set(
        conn.execute(
            "select reason_text, sample_cause, sample_of from reason where sample_cause is not null"
        ).fetchall()
    )
    if saved_sample and not stored_sample:
        with conn.cursor() as cursor:
            cursor.executemany(
                "update reason set sample_cause = %s, sample_of = %s where reason_key = md5(%s)",
                [(cause, size, text) for text, cause, size in saved_sample],
            )
    elif saved_sample and stored_sample != saved_sample:
        raise LabelsConflict("the database holds a different sample from the saved one")

    try:
        return _restore_answers(conn, labels)
    except psycopg.IntegrityError as error:
        raise LabelsConflict(
            f"a saved answer clashes with a stored one ({error.diag.constraint_name})"
        ) from error


def _restore_answers(conn: Conn, labels: Sequence[Label]) -> int:
    added = 0
    answers = [(label.reason_text, label.decision) for label in labels if label.decision]
    for reason_text, decision in _in_dependency_order(answers):
        inserted = conn.execute(
            "insert into decision"
            " (decision_id, reason_key, pass, cause, note, supersedes, decided_at)"
            " values (%s, md5(%s), %s, %s, %s, %s, %s)"
            " on conflict (decision_id) do nothing returning decision_id",
            (
                decision.decision_id,
                reason_text,
                decision.pass_,
                decision.cause,
                decision.note,
                decision.supersedes,
                decision.decided_at,
            ),
        ).fetchone()
        if inserted is not None:
            added += 1
            continue
        stored_decision = conn.execute(
            "select reason_key = md5(%s), pass, cause, note, supersedes, decided_at"
            " from decision where decision_id = %s",
            (reason_text, decision.decision_id),
        ).fetchone()
        expected = (
            True,
            decision.pass_,
            decision.cause,
            decision.note,
            decision.supersedes,
            decision.decided_at,
        )
        if stored_decision != expected:
            raise LabelsConflict(f"answer {decision.decision_id} differs from the stored one")
    return added


def main(argv: list[str] | None = None) -> int:
    from mtd_review.local import open_home

    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--labels", type=Path, default=LABELS)
    parser.add_argument(
        "--force", action="store_true", help="overwrite even if answers would be dropped"
    )
    args = parser.parse_args(argv)
    with open_home() as conn:
        try:
            rows = save(conn, args.labels, force=args.force)
        except SaveRefused as refused:
            print(f"review-save: nothing written: {refused}", file=sys.stderr)
            return 1
    print(f"{rows} rows saved to {args.labels}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
