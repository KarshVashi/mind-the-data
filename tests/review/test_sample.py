"""The D80 sample: up to 12 texts per rule group, in md5 order, drawn once."""

import collections
import hashlib
import threading

import pytest

from mtd_review import db, load, rule, sample

from .helpers import TEXTS, Conn, key, sampled


def expected_sample(texts: list[str]) -> dict[str, tuple[str, int]]:
    """Worked out in Python, apart from the database: the rule's groups and md5 order."""
    groups: dict[str, list[str]] = collections.defaultdict(list)
    for text in texts:
        groups[rule.named_cause(text)].append(text)
    picked: dict[str, tuple[str, int]] = {}
    for cause, members in groups.items():
        order = sorted(members, key=lambda t: hashlib.md5(("d80" + key(t)).encode()).hexdigest())
        picked |= {text: (cause, len(members)) for text in order[:12]}
    return picked


def loaded_texts(conn: Conn) -> list[str]:
    load.load(conn, texts=TEXTS, labels=None)
    return [str(text) for (text,) in conn.execute("select reason_text from reason").fetchall()]


def test_up_to_12_per_group_in_md5_order_and_small_groups_in_full(review_conn: Conn) -> None:
    texts = loaded_texts(review_conn)
    groups = sample.draw(review_conn, rule.judge())
    expected = expected_sample(texts)
    assert sampled(review_conn) == expected

    by_cause = {group.cause: group for group in groups}
    # The fixture has 13 texts the rule calls train cancellations: one is left out.
    assert (by_cause["Train cancellations"].texts, by_cause["Train cancellations"].sampled) == (
        13,
        12,
    )
    assert all(g.sampled == g.texts for g in groups if g.cause != "Train cancellations")
    assert sum(g.sampled for g in groups) == len(expected) == len(texts) - 1


def test_a_second_draw_is_refused(review_conn: Conn) -> None:
    loaded_texts(review_conn)
    sample.draw(review_conn, rule.judge())
    drawn = sampled(review_conn)
    with pytest.raises(sample.SampleRefused, match="drawn already"):
        sample.draw(review_conn, rule.judge())
    assert sampled(review_conn) == drawn


def test_two_draws_at_once_give_one_sample(review_conn: Conn) -> None:
    loaded_texts(review_conn)
    info = review_conn.info.dsn
    outcomes: list[str] = []
    start = threading.Barrier(2)

    def draw() -> None:
        with db.connect(info, autocommit=True) as conn:
            start.wait(timeout=10)
            try:
                sample.draw(conn, rule.judge())
                outcomes.append("drawn")
            except sample.SampleRefused:
                outcomes.append("refused")

    threads = [threading.Thread(target=draw) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["drawn", "refused"]


def test_no_draw_without_texts(review_conn: Conn) -> None:
    with pytest.raises(sample.SampleRefused, match="no texts"):
        sample.draw(review_conn, rule.judge())


def test_no_draw_without_the_judges_answers(review_conn: Conn) -> None:
    loaded_texts(review_conn)
    with pytest.raises(sample.SampleRefused, match="no answer from rule@000000000000"):
        sample.draw(review_conn, "rule@000000000000")
    assert sampled(review_conn) == {}
