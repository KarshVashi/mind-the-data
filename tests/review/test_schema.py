"""The eight rules the review desk database enforces, each tried on real Postgres.

Every test checks the name of the constraint that refused the write, so it
fails if that constraint is removed, even when another one would catch a
similar mistake.
"""

import hashlib
import threading
import uuid
from collections.abc import Callable
from datetime import date

import psycopg
import pytest
from psycopg import errors
from psycopg.rows import TupleRow

Conn = psycopg.Connection[TupleRow]

TEXT = "minor delays due to a signal failure at baker street"
OTHER_TEXT = "severe delays due to a faulty train at oxford circus"


def add_reason(
    conn: Conn,
    text: str = TEXT,
    sample_cause: str | None = None,
    sample_of: int | None = None,
) -> str:
    row = conn.execute(
        "insert into reason"
        " (reason_text, line_ids, minutes, first_seen, last_seen, sample_cause, sample_of)"
        " values (%s, 'bakerloo', 42, %s, %s, %s, %s) returning reason_key",
        (text, date(2026, 11, 4), date(2026, 11, 14), sample_cause, sample_of),
    ).fetchone()
    assert row is not None
    return str(row[0])


def add_decision(
    conn: Conn,
    reason_key: str,
    *,
    cause: str = "Signal failures",
    pass_: int = 1,
    note: str | None = None,
    supersedes: uuid.UUID | None = None,
    decision_id: uuid.UUID | None = None,
) -> uuid.UUID:
    new_id = decision_id or uuid.uuid4()
    conn.execute(
        "insert into decision (decision_id, reason_key, pass, cause, note, supersedes)"
        " values (%s, %s, %s, %s, %s, %s)",
        (new_id, reason_key, pass_, cause, note, supersedes),
    )
    return new_id


def refused_by(error: type[Exception], constraint: str, write: Callable[[], object]) -> None:
    with pytest.raises(error) as caught:
        write()
    assert isinstance(caught.value, psycopg.Error)
    assert caught.value.diag.constraint_name == constraint


# Rule 1: a text's key always matches its text.


def test_rule1_key_is_the_md5_of_the_text(conn: Conn) -> None:
    key = add_reason(conn)
    assert key == hashlib.md5(TEXT.encode()).hexdigest()


def test_rule1_key_is_the_md5_of_the_utf8_bytes(conn: Conn) -> None:
    text = "severe delays at king’s cross st. pancras"
    key = add_reason(conn, text)
    assert key == hashlib.md5(text.encode("utf-8")).hexdigest()


def test_rule1_key_cannot_be_given(conn: Conn) -> None:
    with pytest.raises(errors.GeneratedAlways):
        conn.execute(
            "insert into reason (reason_text, reason_key, line_ids, minutes, first_seen, last_seen)"
            " values (%s, 'not-the-md5', 'bakerloo', 1, current_date, current_date)",
            (TEXT,),
        )


def test_rule1_key_cannot_be_changed(conn: Conn) -> None:
    key = add_reason(conn)
    with pytest.raises(errors.GeneratedAlways):
        conn.execute("update reason set reason_key = 'not-the-md5' where reason_key = %s", (key,))


def test_rule1_one_row_per_text(conn: Conn) -> None:
    add_reason(conn)
    refused_by(errors.UniqueViolation, "reason_pkey", lambda: add_reason(conn))


# Rule 2: only a listed cause can be chosen.


def test_rule2_answer_names_a_listed_cause(conn: Conn) -> None:
    key = add_reason(conn)
    refused_by(
        errors.ForeignKeyViolation,
        "decision_cause_fkey",
        lambda: add_decision(conn, key, cause="Leaves on the line"),
    )


def test_rule2_prediction_names_a_listed_cause(conn: Conn) -> None:
    key = add_reason(conn)
    refused_by(
        errors.ForeignKeyViolation,
        "prediction_cause_fkey",
        lambda: conn.execute(
            "insert into prediction (judge, reason_key, cause)"
            " values ('rule@0123456789ab', %s, 'Leaves on the line')",
            (key,),
        ),
    )


# Rule 3: one first answer per text and pass.


def test_rule3_second_first_answer_refused(conn: Conn) -> None:
    key = add_reason(conn)
    add_decision(conn, key)
    refused_by(
        errors.UniqueViolation,
        "decision_one_first_answer",
        lambda: add_decision(conn, key, cause="Faulty trains"),
    )


def test_rule3_each_pass_has_its_own_first_answer(conn: Conn) -> None:
    key = add_reason(conn)
    add_decision(conn, key, pass_=1)
    add_decision(conn, key, pass_=2)
    add_decision(conn, add_reason(conn, OTHER_TEXT), pass_=1)


def race(conninfo: str, writes: list[Callable[[Conn], object]]) -> list[Exception | None]:
    """Run each write on its own connection, all released at once. None means it committed."""
    # A timeout, and daemon threads, so a failed connection fails the test
    # instead of hanging the run.
    barrier = threading.Barrier(len(writes), timeout=10)
    outcomes: list[Exception | None] = [None] * len(writes)

    def run(index: int) -> None:
        with psycopg.connect(conninfo) as own:
            try:
                barrier.wait()
                writes[index](own)
                own.commit()
            except (psycopg.Error, threading.BrokenBarrierError) as exc:
                outcomes[index] = exc

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(len(writes))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)
    return outcomes


def assert_one_winner(outcomes: list[Exception | None], constraint: str) -> None:
    losers = [outcome for outcome in outcomes if outcome is not None]
    assert len(losers) == len(outcomes) - 1
    for loser in losers:
        assert isinstance(loser, errors.UniqueViolation)
        assert loser.diag.constraint_name == constraint


def test_rule3_eight_simultaneous_first_answers_one_succeeds(conn: Conn, conninfo: str) -> None:
    key = add_reason(conn)
    writes: list[Callable[[Conn], object]] = [lambda own: add_decision(own, key) for _ in range(8)]
    assert_one_winner(race(conninfo, writes), "decision_one_first_answer")
    assert conn.execute("select count(*) from decision").fetchone() == (1,)


# Rule 4: an answer is replaced at most once, and never by itself.


def test_rule4_answer_replaced_only_once(conn: Conn) -> None:
    key = add_reason(conn)
    first = add_decision(conn, key)
    add_decision(conn, key, cause="Faulty trains", note="names the train first", supersedes=first)
    refused_by(
        errors.UniqueViolation,
        "decision_supersedes_key",
        lambda: add_decision(conn, key, note="second try", supersedes=first),
    )


def test_rule4_eight_simultaneous_replacements_one_succeeds(conn: Conn, conninfo: str) -> None:
    key = add_reason(conn)
    first = add_decision(conn, key)
    writes: list[Callable[[Conn], object]] = [
        lambda own: add_decision(own, key, note="changed my mind", supersedes=first)
        for _ in range(8)
    ]
    assert_one_winner(race(conninfo, writes), "decision_supersedes_key")


def test_rule4_answer_cannot_replace_itself(conn: Conn) -> None:
    key = add_reason(conn)
    own_id = uuid.uuid4()
    refused_by(
        errors.CheckViolation,
        "decision_not_own_replacement",
        lambda: add_decision(conn, key, note="loop", supersedes=own_id, decision_id=own_id),
    )


# Rule 5: a replacement stays on the same text and pass.


def test_rule5_replacement_on_another_text_refused(conn: Conn) -> None:
    first = add_decision(conn, add_reason(conn))
    other = add_reason(conn, OTHER_TEXT)
    refused_by(
        errors.ForeignKeyViolation,
        "decision_replaces_same_text_pass",
        lambda: add_decision(conn, other, note="wrong text", supersedes=first),
    )


def test_rule5_replacement_in_another_pass_refused(conn: Conn) -> None:
    key = add_reason(conn)
    first = add_decision(conn, key, pass_=1)
    refused_by(
        errors.ForeignKeyViolation,
        "decision_replaces_same_text_pass",
        lambda: add_decision(conn, key, pass_=2, note="wrong pass", supersedes=first),
    )


def test_rule5_replacement_of_unknown_answer_refused(conn: Conn) -> None:
    key = add_reason(conn)
    refused_by(
        errors.ForeignKeyViolation,
        "decision_replaces_same_text_pass",
        lambda: add_decision(conn, key, note="nothing to replace", supersedes=uuid.uuid4()),
    )


# Rule 6: a changed answer, or "Other named cause", needs a note; a note is never blank.


def test_rule6_replacement_needs_a_note(conn: Conn) -> None:
    key = add_reason(conn)
    first = add_decision(conn, key)
    refused_by(
        errors.CheckViolation,
        "decision_replacement_has_note",
        lambda: add_decision(conn, key, cause="Faulty trains", supersedes=first),
    )


def test_rule6_other_named_cause_needs_a_note(conn: Conn) -> None:
    key = add_reason(conn)
    refused_by(
        errors.CheckViolation,
        "decision_other_cause_has_note",
        lambda: add_decision(conn, key, cause="Other named cause"),
    )
    add_decision(conn, key, cause="Other named cause", note="infrastructure damage")


@pytest.mark.parametrize("blank", ["", " ", "\t\n"])
def test_rule6_note_never_blank(conn: Conn, blank: str) -> None:
    key = add_reason(conn)
    refused_by(
        errors.CheckViolation,
        "decision_note_not_blank",
        lambda: add_decision(conn, key, note=blank),
    )


# Rule 7: answers are never edited or deleted.


def test_rule7_answer_cannot_be_edited(conn: Conn) -> None:
    add_decision(conn, add_reason(conn))
    with pytest.raises(errors.RestrictViolation):
        conn.execute("update decision set cause = 'Faulty trains'")
    assert conn.execute("select cause from decision").fetchone() == ("Signal failures",)


def test_rule7_answer_cannot_be_deleted(conn: Conn) -> None:
    add_decision(conn, add_reason(conn))
    with pytest.raises(errors.RestrictViolation):
        conn.execute("delete from decision")
    assert conn.execute("select count(*) from decision").fetchone() == (1,)


def test_rule7_truncate_still_works(conn: Conn) -> None:
    add_decision(conn, add_reason(conn))
    conn.execute("truncate decision")
    assert conn.execute("select count(*) from decision").fetchone() == (0,)


# Rule 8: a sampled text records the size of its group.


@pytest.mark.parametrize(("sample_cause", "sample_of"), [("Signal failures", None), (None, 12)])
def test_rule8_sample_columns_both_or_neither(
    conn: Conn, sample_cause: str | None, sample_of: int | None
) -> None:
    refused_by(
        errors.CheckViolation,
        "reason_sample_both_or_neither",
        lambda: add_reason(conn, sample_cause=sample_cause, sample_of=sample_of),
    )


def test_rule8_both_or_neither_accepted(conn: Conn) -> None:
    add_reason(conn)
    add_reason(conn, OTHER_TEXT, sample_cause="Faulty trains", sample_of=12)


# The view the queue and the save read from.


def test_current_decision_hides_replaced_answers(conn: Conn) -> None:
    key = add_reason(conn)
    first = add_decision(conn, key)
    second = add_decision(
        conn, key, cause="Faulty trains", note="train named first", supersedes=first
    )
    third = add_decision(conn, key, note="back to signals", supersedes=second)
    rows = conn.execute("select decision_id from current_decision").fetchall()
    assert rows == [(third,)]
