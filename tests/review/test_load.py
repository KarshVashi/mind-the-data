"""Loading the fetched texts, the seed and the saved labels, on real Postgres."""

import csv
import shutil
from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest

from mtd_review import fetch, labels, load, rule, sample

from .helpers import TEXTS, Conn, answer, sampled, snapshot


def write_texts(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fetch.COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def fixture_rows() -> list[dict[str, str]]:
    with TEXTS.open(newline="") as handle:
        return list(csv.DictReader(handle))


def test_fixture_texts_are_normalised_and_include_unnamed_causes() -> None:
    texts = [row["reason_text"] for row in fixture_rows()]
    assert 50 <= len(texts) <= 70
    assert all(rule.normalise(text) == text for text in texts)
    unnamed = [text for text in texts if rule.named_cause(text) == rule.NO_CAUSE]
    assert any("gas leak" in text for text in unnamed)
    assert any("vandalism" in text for text in unnamed)


def test_load_adds_causes_texts_and_the_judges_answers(review_conn: Conn) -> None:
    loaded = load.load(review_conn, texts=TEXTS, labels=None)
    texts = [row["reason_text"] for row in fixture_rows()]
    assert (loaded.texts, loaded.texts_added) == (len(texts), len(texts))
    assert loaded.judge == rule.judge()
    assert loaded.judge.startswith("rule@") and len(loaded.judge) == len("rule@") + 12

    causes: dict[str, bool] = dict(
        review_conn.execute("select cause, in_rule from cause").fetchall()
    )
    expected = {p.cause: True for p in rule.read_patterns()}
    expected |= {rule.NO_CAUSE: False, rule.OTHER_CAUSE: False}
    assert causes == expected

    predictions: dict[str, str] = dict(
        review_conn.execute(
            "select r.reason_text, p.cause from prediction as p"
            " join reason as r using (reason_key) where p.judge = %s",
            (loaded.judge,),
        ).fetchall()
    )
    assert predictions == {text: rule.named_cause(text) for text in texts}


def test_loading_twice_gives_the_same_rows(review_conn: Conn) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    first = snapshot(review_conn)
    again = load.load(review_conn, texts=TEXTS, labels=None)
    assert again.texts_added == 0
    assert snapshot(review_conn) == first


def test_a_newer_fetch_updates_counts_but_never_the_sample(
    review_conn: Conn, tmp_path: Path
) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    sample.draw(review_conn, rule.judge())
    drawn = sampled(review_conn)
    rows = fixture_rows()
    for row in rows:
        row["minutes"] = str(int(row["minutes"]) + 7)
        row["last_seen"] = "2026-12-20"
    rows.append(
        {
            "reason_text": "central line: minor delays due to train cancellations at ealing.",
            "line_ids": "central",
            "minutes": "30",
            "first_seen": "2026-12-01",
            "last_seen": "2026-12-01",
        }
    )
    loaded = load.load(review_conn, texts=write_texts(tmp_path / "newer.csv", rows), labels=None)
    assert loaded.texts_added == 1
    assert sampled(review_conn) == drawn
    stored: dict[str, int] = dict(
        review_conn.execute("select reason_text, minutes from reason").fetchall()
    )
    assert all(stored[row["reason_text"]] == int(row["minutes"]) for row in rows)


def test_a_text_that_disappears_keeps_its_labels(review_conn: Conn, tmp_path: Path) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    rows = fixture_rows()
    gone = rows[3]["reason_text"]
    decision_id = answer(review_conn, gone, "Points failures")
    load.load(
        review_conn, texts=write_texts(tmp_path / "fewer.csv", rows[:3] + rows[4:]), labels=None
    )
    still = review_conn.execute(
        "select r.minutes, d.decision_id, p.cause from reason as r"
        " join decision as d using (reason_key) join prediction as p using (reason_key)"
        " where r.reason_text = %s",
        (gone,),
    ).fetchall()
    assert still == [(int(rows[3]["minutes"]), decision_id, rule.named_cause(gone))]


def test_an_edited_pattern_is_a_new_judge_beside_the_old(review_conn: Conn, tmp_path: Path) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    seed = tmp_path / "disruption_cause_patterns.csv"
    shutil.copy(rule.SEED, seed)
    with seed.open("a") as handle:
        handle.write('Infrastructure damage,"(^|[^a-z])infrastructure damage",20\n')
    new = load.load(review_conn, texts=TEXTS, labels=None, seed=seed)
    assert new.judge != rule.judge()
    judges: dict[str, int] = dict(
        review_conn.execute("select judge, count(*) from prediction group by judge").fetchall()
    )
    assert judges == {rule.judge(): new.texts, new.judge: new.texts}
    changed = review_conn.execute(
        "select r.reason_text from prediction as old"
        " join prediction as new using (reason_key) join reason as r using (reason_key)"
        " where old.judge = %s and new.judge = %s and old.cause <> new.cause",
        (rule.judge(), new.judge),
    ).fetchall()
    assert changed and all("infrastructure damage" in text for (text,) in changed)
    assert review_conn.execute(
        "select in_rule from cause where cause = 'Infrastructure damage'"
    ).fetchone() == (True,)


def test_a_cause_taken_out_of_the_seed_is_kept_out_of_the_rule(
    review_conn: Conn, tmp_path: Path
) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    seed = tmp_path / "disruption_cause_patterns.csv"
    lines = rule.SEED.read_text().splitlines(keepends=True)
    seed.write_text("".join(line for line in lines if not line.startswith("Late running,")))
    load.load(review_conn, texts=TEXTS, labels=None, seed=seed)
    assert review_conn.execute(
        "select in_rule from cause where cause = 'Late running'"
    ).fetchone() == (False,)


def test_a_load_that_fails_half_way_leaves_the_old_data(
    review_conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    answer(review_conn, fixture_rows()[0]["reason_text"], "Train cancellations")
    before = snapshot(review_conn)
    rows = [{**row, "minutes": "1"} for row in fixture_rows()]
    rows.append({**rows[0], "reason_text": "a text that is new"})

    def fail(*args: object) -> None:
        raise RuntimeError("stopped after the texts were written")

    monkeypatch.setattr(load, "add_predictions", fail)
    with pytest.raises(RuntimeError, match="stopped after"):
        load.load(review_conn, texts=write_texts(tmp_path / "newer.csv", rows), labels=None)
    assert snapshot(review_conn) == before


def test_a_conflicting_saved_answer_leaves_the_old_data(review_conn: Conn, tmp_path: Path) -> None:
    load.load(review_conn, texts=TEXTS, labels=None)
    text = fixture_rows()[0]["reason_text"]
    answer(review_conn, text, "Train cancellations")
    saved = tmp_path / "labels.csv"
    labels.save(review_conn, saved)
    before = snapshot(review_conn)

    # Another database's first answer to the same text and pass.
    with saved.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    rows[0]["decision_id"] = "00000000-0000-4000-8000-000000000001"
    rows[0]["cause"] = "Signal failures"
    with saved.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=labels.COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    rows_changed = [{**row, "minutes": "1"} for row in fixture_rows()]
    with pytest.raises(labels.LabelsConflict, match="decision_one_first_answer"):
        load.load(
            review_conn, texts=write_texts(tmp_path / "newer.csv", rows_changed), labels=saved
        )
    assert snapshot(review_conn) == before


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("reason_text", "", "empty reason_text"),
        ("reason_text", None, "repeated reason_text"),
        ("minutes", "many", "invalid literal"),
        ("first_seen", "4 November", "Invalid isoformat"),
        ("reason_text", "minor delays  at bank.", "not normalised"),
        ("reason_text", "Minor delays at bank.", "not normalised"),
    ],
)
def test_a_malformed_fetch_is_refused_before_the_database_is_touched(
    review_conn: Conn, tmp_path: Path, field: str, value: str | None, message: str
) -> None:
    rows = fixture_rows()
    # None: repeat the first text further down.
    rows[5][field] = rows[0][field] if value is None else value
    before = snapshot(review_conn)
    with pytest.raises(ValueError, match=message):
        load.load(review_conn, texts=write_texts(tmp_path / "bad.csv", rows), labels=None)
    assert snapshot(review_conn) == before


def test_a_fetch_with_other_columns_is_refused(review_conn: Conn, tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text("reason_text,line_ids,minutes\nsome text,central,3\n")
    with pytest.raises(ValueError, match="columns must be"):
        load.load(review_conn, texts=path, labels=None)


def test_load_needs_autocommit(new_db: Callable[[], str]) -> None:
    with psycopg.connect(new_db()) as conn, pytest.raises(ValueError, match="autocommit"):
        load.load(conn, texts=TEXTS, labels=None)


def test_the_fetch_normalises_text_as_the_model_does() -> None:
    expression = "lower(trim(regexp_replace(replace(coalesce(reason, ''), '|', ' '), '\\s+', ' ')))"
    model = Path(rule.REPO_ROOT, "transform/models/intermediate/int_status_causes.sql")
    assert expression in fetch.QUERY.read_text()
    assert expression in model.read_text()
