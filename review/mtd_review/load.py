"""Load the fetched texts, the seed and the saved labels into the review database.

    make review-load

All in one transaction: a load that fails part way leaves the old data as it
was. Loading twice gives the same rows. A text missing from a newer fetch
keeps its row and its answers. The sample is never changed here; a saved one
is only filled in where the database has none. After a pattern edit, running
it again adds the new judge's answers, with no AWS needed.
"""

import argparse
import csv
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import TupleRow

from mtd_review import labels as saved_labels
from mtd_review import rule
from mtd_review.fetch import COLUMNS as TEXT_COLUMNS
from mtd_review.fetch import OUT as TEXTS

Conn = psycopg.Connection[TupleRow]


@dataclass(frozen=True)
class Text:
    reason_text: str
    line_ids: str
    minutes: int
    first_seen: date
    last_seen: date


@dataclass(frozen=True)
class Loaded:
    judge: str
    texts: int
    texts_added: int
    answers_added: int
    # Causes in the saved answers that the seed no longer has.
    causes_not_in_rule: tuple[str, ...]


def read_texts(path: Path) -> list[Text]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != TEXT_COLUMNS:
            raise ValueError(f"{path}: columns must be {', '.join(TEXT_COLUMNS)}")
        texts: list[Text] = []
        seen: set[str] = set()
        for row in reader:
            where = f"{path}, line {reader.line_num}"
            try:
                text = Text(
                    reason_text=row["reason_text"],
                    line_ids=row["line_ids"],
                    minutes=int(row["minutes"]),
                    first_seen=date.fromisoformat(row["first_seen"]),
                    last_seen=date.fromisoformat(row["last_seen"]),
                )
            except ValueError as error:
                raise ValueError(f"{where}: {error}") from error
            if not text.reason_text:
                raise ValueError(f"{where}: empty reason_text")
            if rule.normalise(text.reason_text) != text.reason_text:
                raise ValueError(
                    f"{where}: reason_text is not normalised as int_status_causes does"
                )
            if text.reason_text in seen:
                raise ValueError(f"{where}: repeated reason_text")
            seen.add(text.reason_text)
            texts.append(text)
    return texts


def add_causes(conn: Conn, patterns: list[rule.Pattern], saved: set[str]) -> tuple[str, ...]:
    """The seed's causes, the two no pattern gives, and any a saved answer still names."""
    in_rule = [pattern.cause for pattern in patterns]
    clash = set(in_rule) & set(rule.EXTRA_CAUSES)
    if clash:
        raise ValueError(f"the seed must not name {', '.join(sorted(clash))}")
    conn.execute(
        "insert into cause (cause, in_rule) select unnest(%s::text[]), true"
        " on conflict (cause) do update set in_rule = true where not cause.in_rule",
        (in_rule,),
    )
    # A cause taken out of the seed stays, so the answers that name it load.
    conn.execute(
        "update cause set in_rule = false where in_rule and cause <> all(%s::text[])", (in_rule,)
    )
    left_over = sorted(saved - set(in_rule) - set(rule.EXTRA_CAUSES))
    conn.execute(
        "insert into cause (cause, in_rule) select unnest(%s::text[]), false"
        " on conflict (cause) do nothing",
        ([*rule.EXTRA_CAUSES, *left_over],),
    )
    return tuple(left_over)


def add_texts(conn: Conn, texts: list[Text]) -> None:
    """New texts are added; known ones take the fetched counts. The sample is left alone."""
    with conn.cursor() as cursor:
        cursor.executemany(
            "insert into reason (reason_text, line_ids, minutes, first_seen, last_seen)"
            " values (%s, %s, %s, %s, %s)"
            " on conflict (reason_key) do update set"
            " line_ids = excluded.line_ids, minutes = excluded.minutes,"
            " first_seen = excluded.first_seen, last_seen = excluded.last_seen",
            [
                (text.reason_text, text.line_ids, text.minutes, text.first_seen, text.last_seen)
                for text in texts
            ],
        )


def add_predictions(conn: Conn, judge: str, patterns: list[rule.Pattern]) -> None:
    """The judge's answer for every text, old texts included."""
    rows = conn.execute("select reason_key, reason_text from reason").fetchall()
    with conn.cursor() as cursor:
        cursor.executemany(
            "insert into prediction (judge, reason_key, cause) values (%s, %s, %s)"
            " on conflict (judge, reason_key) do update set cause = excluded.cause"
            " where prediction.cause <> excluded.cause",
            [(judge, key, rule.named_cause(text, patterns)) for key, text in rows],
        )


def count_texts(conn: Conn) -> int:
    row = conn.execute("select count(*) from reason").fetchone()
    assert row is not None
    return int(row[0])


def load(conn: Conn, *, texts: Path | None, labels: Path | None, seed: Path = rule.SEED) -> Loaded:
    """Load everything in one transaction. Needs an autocommit connection."""
    if not conn.autocommit:
        raise ValueError("load needs an autocommit connection")
    # Every file is read and checked before the database is touched.
    patterns = rule.read_patterns(seed)
    judge = rule.judge(seed)
    fetched = read_texts(texts) if texts is not None else []
    saved = saved_labels.read(labels) if labels is not None and labels.exists() else []
    with conn.transaction():
        before = count_texts(conn)
        not_in_rule = add_causes(conn, patterns, saved_labels.causes_named(saved))
        add_texts(conn, fetched)
        answers_added = saved_labels.restore(conn, saved)
        add_predictions(conn, judge, patterns)
        after = count_texts(conn)
    return Loaded(
        judge=judge,
        texts=after,
        texts_added=after - before,
        answers_added=answers_added,
        causes_not_in_rule=not_in_rule,
    )


def main(argv: list[str] | None = None) -> int:
    from mtd_review.local import open_home

    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--texts", type=Path, help=f"the fetched texts, usually {TEXTS}; leave out to skip"
    )
    parser.add_argument("--labels", type=Path, default=saved_labels.LABELS)
    args = parser.parse_args(argv)
    if not args.labels.exists():
        print(f"no saved labels at {args.labels}; loading without them")
    if args.texts is not None and not args.texts.exists():
        parser.error(f"{args.texts} is missing: run make review-fetch, or set REVIEW_TEXTS=")
    with open_home() as conn:
        try:
            loaded = load(conn, texts=args.texts, labels=args.labels)
        except ValueError as refused:
            # Nothing was written: the files are checked first, and the rest is one transaction.
            print(f"review-load: nothing changed: {refused}", file=sys.stderr)
            return 1
    print(
        f"{loaded.texts} texts ({loaded.texts_added} new), {loaded.answers_added} saved answers"
        f" added, predictions by {loaded.judge}"
    )
    if loaded.causes_not_in_rule:
        print("saved answers name causes the seed no longer has:", *loaded.causes_not_in_rule)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
