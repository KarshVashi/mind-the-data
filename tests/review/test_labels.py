"""Saving the answers to the CSV and rebuilding the database from it."""

import csv
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mtd_review import db, labels, load, rule, sample

from .helpers import TEXTS, Conn, answer, key, sampled, snapshot

T0 = datetime(2026, 12, 24, 9, 30, tzinfo=UTC)


def answered_part_of_the_sample(conn: Conn) -> dict[str, object]:
    """Load the fixture, draw the sample and answer some of it, with one answer replaced."""
    load.load(conn, texts=TEXTS, labels=None)
    sample.draw(conn, rule.judge())
    drawn = sorted(sampled(conn))
    first, second, third, fourth = drawn[:4]
    replaced = answer(conn, first, "Signal failures", decided_at=T0)
    replacement = answer(
        conn,
        first,
        "Points failures",
        note="names the points first",
        supersedes=replaced,
        decided_at=T0 + timedelta(minutes=5),
    )
    answer(conn, second, rule.OTHER_CAUSE, note="infrastructure damage", decided_at=T0)
    answer(conn, third, rule.NO_CAUSE, decided_at=T0 + timedelta(seconds=1, microseconds=7))
    answer(conn, third, rule.NO_CAUSE, pass_=2, decided_at=T0 + timedelta(days=3))
    # Times in another zone are saved in UTC.
    answer(
        conn, fourth, "Faulty trains", decided_at=datetime.fromisoformat("2026-12-24T12:00+05:30")
    )
    unsampled = next(
        str(text)
        for (text,) in conn.execute("select reason_text from reason where sample_cause is null")
    )
    answer(conn, unsampled, "Train cancellations", decided_at=T0)
    return {"drawn": drawn, "replaced": replaced, "replacement": replacement, "gap": unsampled}


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def test_save_writes_every_answer_and_every_sampled_text(review_conn: Conn, tmp_path: Path) -> None:
    made = answered_part_of_the_sample(review_conn)
    review_conn.execute("set time zone 'America/New_York'")
    path = tmp_path / "labels.csv"
    assert labels.save(review_conn, path) == len(read_rows(path))

    assert path.read_text().splitlines()[0] == ",".join(labels.COLUMNS)
    rows = read_rows(path)
    ids = [row["decision_id"] for row in rows if row["decision_id"]]
    # Replaced answers too, and the answer to a text outside the sample.
    assert str(made["replaced"]) in ids and str(made["replacement"]) in ids
    assert any(row["reason_text"] == made["gap"] and row["sample_cause"] == "" for row in rows)
    assert len(ids) == 7
    # One row with no answer for each sampled text not yet answered.
    drawn = made["drawn"]
    assert isinstance(drawn, list)
    unanswered = {row["reason_text"] for row in rows if not row["decision_id"]}
    assert unanswered == set(drawn[4:])
    assert {row["reason_text"] for row in rows if row["sample_cause"]} == set(drawn)

    times = [row["decided_at"] for row in rows if row["decided_at"]]
    assert all(time.endswith("+00:00") for time in times)
    assert "2026-12-24T06:30:00.000000+00:00" in times
    assert "2026-12-24T09:30:01.000007+00:00" in times

    # Ordered by reason_key (byte order), pass, decided_at, decision_id.
    order = [
        (key(row["reason_text"]), row["pass"], row["decided_at"], row["decision_id"])
        for row in rows
    ]
    assert order == sorted(order)


def test_saving_twice_gives_the_same_bytes(review_conn: Conn, tmp_path: Path) -> None:
    answered_part_of_the_sample(review_conn)
    labels.save(review_conn, tmp_path / "first.csv")
    labels.save(review_conn, tmp_path / "second.csv")
    assert (tmp_path / "first.csv").read_bytes() == (tmp_path / "second.csv").read_bytes()


def test_rebuilding_an_empty_database_from_the_csv_gives_the_same_file(
    review_conn: Conn, new_db: Callable[[], str], tmp_path: Path
) -> None:
    """The acceptance check for PR 3 of the review desk."""
    answered_part_of_the_sample(review_conn)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)

    with db.connect(new_db(), autocommit=True) as rebuilt:
        loaded = load.load(rebuilt, texts=None, labels=saved)
        assert loaded.answers_added == 7
        again = tmp_path / "again.csv"
        labels.save(rebuilt, again)
        assert again.read_bytes() == saved.read_bytes()
        assert sampled(rebuilt) == sampled(review_conn)
        with pytest.raises(sample.SampleRefused):
            sample.draw(rebuilt, rule.judge())
        # Loading the same files again changes nothing.
        load.load(rebuilt, texts=None, labels=saved)
        labels.save(rebuilt, again)
        assert again.read_bytes() == saved.read_bytes()


def test_a_saved_file_loads_into_the_database_it_came_from(
    review_conn: Conn, tmp_path: Path
) -> None:
    answered_part_of_the_sample(review_conn)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    loaded = load.load(review_conn, texts=TEXTS, labels=saved)
    assert loaded.answers_added == 0
    labels.save(review_conn, tmp_path / "again.csv")
    assert (tmp_path / "again.csv").read_bytes() == saved.read_bytes()


def edit_saved(path: Path, change: Callable[[list[dict[str, str]]], None]) -> None:
    rows = read_rows(path)
    change(rows)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=labels.COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def first_answered(rows: list[dict[str, str]]) -> dict[str, str]:
    return next(row for row in rows if row["decision_id"])


def first_sampled(rows: list[dict[str, str]]) -> dict[str, str]:
    return next(row for row in rows if row["sample_cause"])


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: first_answered(rows).update(note="a note added later"),
        lambda rows: first_answered(rows).update(decided_at="2026-12-25T00:00:00.000000+00:00"),
        lambda rows: [
            row.update(sample_of="14")
            for row in rows
            if row["sample_cause"] == "Train cancellations"
        ],
    ],
    ids=["changed note", "changed time", "changed sample"],
)
def test_a_saved_file_that_disagrees_is_refused(
    review_conn: Conn, tmp_path: Path, change: Callable[[list[dict[str, str]]], None]
) -> None:
    answered_part_of_the_sample(review_conn)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    edit_saved(saved, change)
    with pytest.raises(labels.LabelsConflict):
        load.load(review_conn, texts=None, labels=saved)


def test_a_cause_the_seed_dropped_still_loads(
    review_conn: Conn, new_db: Callable[[], str], tmp_path: Path
) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    text = next(str(t) for (t,) in review_conn.execute("select reason_text from reason"))
    answer(review_conn, text, "Late running", decided_at=T0)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    seed = tmp_path / "disruption_cause_patterns.csv"
    lines = rule.SEED.read_text().splitlines(keepends=True)
    seed.write_text("".join(line for line in lines if not line.startswith("Late running,")))
    with db.connect(new_db(), autocommit=True) as rebuilt:
        loaded = load.load(rebuilt, texts=None, labels=saved, seed=seed)
        assert loaded.causes_not_in_rule == ("Late running",)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda rows: [row.update(extra="x") for row in rows], "columns must be"),
        (lambda rows: first_answered(rows).update(cause=""), "an answer needs"),
        (
            lambda rows: first_answered(rows).update(decided_at="2026-12-24T09:30:00"),
            "no time zone",
        ),
        (
            lambda rows: first_sampled(rows).update(
                decision_id="",
                cause="",
                decided_at="",
                sample_cause="",
                sample_of="",
                note="",
                supersedes="",
                **{"pass": ""},
            ),
            "neither an answer",
        ),
    ],
    ids=["extra column", "answer without cause", "naive time", "empty row"],
)
def test_a_malformed_saved_file_is_refused(
    review_conn: Conn,
    tmp_path: Path,
    change: Callable[[list[dict[str, str]]], None],
    message: str,
) -> None:
    answered_part_of_the_sample(review_conn)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    rows = read_rows(saved)
    change(rows)
    with saved.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match=message):
        labels.read(saved)


def test_a_database_with_another_sample_refuses_the_saved_one(
    review_conn: Conn, new_db: Callable[[], str], tmp_path: Path
) -> None:
    answered_part_of_the_sample(review_conn)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    with db.connect(new_db(), autocommit=True) as other:
        # A trial draw over fewer texts gives a different sample.
        fewer = tmp_path / "fewer.csv"
        fewer.write_text("".join(TEXTS.read_text().splitlines(keepends=True)[:-10]))
        load.load(other, texts=fewer, labels=None)
        sample.draw(other, rule.judge())
        before = snapshot(other)
        with pytest.raises(labels.LabelsConflict, match="different sample"):
            load.load(other, texts=None, labels=saved)
        assert snapshot(other) == before


def test_save_refuses_to_drop_what_the_file_holds(
    review_conn: Conn, new_db: Callable[[], str], tmp_path: Path
) -> None:
    answered_part_of_the_sample(review_conn)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    kept = saved.read_bytes()
    with db.connect(new_db(), autocommit=True) as empty:
        with pytest.raises(labels.SaveRefused, match="lacks 7 saved answers and 54 sampled"):
            labels.save(empty, saved)
        assert saved.read_bytes() == kept
        labels.save(empty, saved, force=True)
        assert saved.read_text() == ",".join(labels.COLUMNS) + "\n"


def test_a_replacement_saved_before_its_original_still_rebuilds(
    review_conn: Conn, new_db: Callable[[], str], tmp_path: Path
) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    text = next(str(t) for (t,) in review_conn.execute("select reason_text from reason"))
    # A clock that went back: the replacement sorts first in the file.
    original = answer(review_conn, text, "Signal failures", decided_at=T0)
    answer(
        review_conn,
        text,
        "Points failures",
        note="names the points first",
        supersedes=original,
        decided_at=T0 - timedelta(hours=1),
    )
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    assert read_rows(saved)[0]["supersedes"] == str(original)
    with db.connect(new_db(), autocommit=True) as rebuilt:
        assert load.load(rebuilt, texts=None, labels=saved).answers_added == 2
        labels.save(rebuilt, tmp_path / "again.csv")
    assert (tmp_path / "again.csv").read_bytes() == saved.read_bytes()


def test_a_saved_sample_with_a_text_missing_is_refused(review_conn: Conn, tmp_path: Path) -> None:
    answered_part_of_the_sample(review_conn)
    saved = tmp_path / "saved.csv"
    labels.save(review_conn, saved)
    rows = read_rows(saved)
    missing = next(row for row in rows if row["sample_cause"] and not row["decision_id"])
    edit_saved(saved, lambda rows: rows.remove(next(r for r in rows if r == missing)))
    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        labels.read(saved)
