"""The accuracy report (D80), worked out by hand. No database."""

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

import pytest

from mtd_review import report, rule
from mtd_review.labels import LABELS, Decision, Label, read

T0 = datetime(2026, 12, 24, 9, 30, tzinfo=UTC)
SIGNALS = "Signal failures"
POINTS = "Points failures"
TRAINS = "Faulty trains"
PATTERNS = [
    rule.Pattern(SIGNALS, "(^|[^a-z])signal failures?([^a-z]|$)", 2),
    rule.Pattern(POINTS, "(^|[^a-z])points failures?([^a-z]|$)", 3),
]


def decision(
    cause: str,
    *,
    pass_: int = 1,
    supersedes: Decision | None = None,
    minutes: int = 0,
) -> Decision:
    return Decision(
        decision_id=uuid.uuid4(),
        pass_=pass_,
        cause=cause,
        note="replaced" if supersedes else None,
        supersedes=supersedes.decision_id if supersedes else None,
        decided_at=T0 + timedelta(minutes=minutes),
    )


def label(
    text: str,
    group: str | None = None,
    group_size: int | None = None,
    answer: Decision | None = None,
) -> Label:
    return Label(
        reason_text=text,
        line_ids="central",
        minutes=10,
        first_seen=date(2026, 11, 4),
        last_seen=date(2026, 11, 5),
        sample_cause=group,
        sample_of=group_size,
        decision=answer,
    )


def group_of(cause: str, size: int, causes: Sequence[str | None]) -> list[Label]:
    """min(size, 12) sampled texts; causes[i] answers text i, None leaves it unread."""
    drawn = min(size, 12)
    answers = list(causes) + [None] * (drawn - len(causes))
    name = cause.lower()
    return [
        label(f"{name} {i:02}", cause, size, decision(c) if c else None)
        for i, c in enumerate(answers)
    ]


def results(labels: list[Label]) -> dict[str, report.GroupResult]:
    return {g.cause: g for g in report.measured(report.collect(labels))}


def test_precision_of_a_group_read_in_part_with_enough_answers() -> None:
    # 12 of 30 drawn, 11 answered, 8 agree: 8/11 = 72.7%, shown as 73%.
    labels = group_of(SIGNALS, 30, [SIGNALS] * 8 + [POINTS] * 2 + [rule.OTHER_CAUSE])
    group = results(labels)[SIGNALS]
    assert (group.texts, group.read, group.agreed) == (30, 11, 8)
    assert not group.read_in_full
    assert group.precision == "8 of 11 (73%)"


def test_a_group_read_in_part_with_under_ten_answers_is_too_few() -> None:
    # 9 answers of a group of 25: too few, but both counts still shown.
    labels = group_of(TRAINS, 25, [TRAINS] * 9)
    assert results(labels)[TRAINS].precision == "too few (9 of 9)"
    # Ten answers is enough: 7/10 = 70%.
    labels = group_of(TRAINS, 25, [TRAINS] * 7 + [SIGNALS] * 3)
    assert results(labels)[TRAINS].precision == "7 of 10 (70%)"


def test_a_small_group_answered_in_full_shows_a_percentage() -> None:
    # A group of 3 is drawn whole: 2 of 3 agree, 66.7% shown as 67%.
    labels = group_of(POINTS, 3, [POINTS, POINTS, SIGNALS])
    group = results(labels)[POINTS]
    assert group.read_in_full
    assert group.precision == "2 of 3 (67%)"
    assert "| Points failures | 3 | 3 | 2 | 2 of 3 (67%); read in full |" in report.render(labels)


def test_a_small_group_not_yet_answered_in_full_is_too_few() -> None:
    labels = group_of(POINTS, 3, [POINTS, POINTS])
    group = results(labels)[POINTS]
    assert not group.read_in_full
    assert group.precision == "too few (2 of 2)"
    assert results(group_of(POINTS, 3, []))[POINTS].precision == "not read"


def test_a_replaced_answer_counts_as_its_replacement() -> None:
    wrong = decision(POINTS)
    labels = [
        label("a", SIGNALS, 2, decision(SIGNALS)),
        # Text b was first answered POINTS, then replaced with SIGNALS.
        label("b", SIGNALS, 2, wrong),
        label("b", SIGNALS, 2, decision(SIGNALS, supersedes=wrong, minutes=5)),
    ]
    group = results(labels)[SIGNALS]
    # Two texts, both read, both agree: the replaced answer no longer counts.
    assert (group.read, group.agreed) == (2, 2)
    assert group.precision == "2 of 2 (100%)"


def test_answers_outside_the_sample_never_count_towards_precision() -> None:
    labels = group_of(SIGNALS, 2, [SIGNALS, POINTS])
    labels += [label("a gap text", answer=decision(SIGNALS))]
    group = results(labels)[SIGNALS]
    assert (group.texts, group.read, group.agreed) == (2, 2, 1)


def test_pass_two_answers_do_not_count_towards_precision() -> None:
    labels = group_of(SIGNALS, 1, [SIGNALS])
    labels.append(label("signal failures 00", SIGNALS, 1, decision(POINTS, pass_=2)))
    assert results(labels)[SIGNALS].agreed == 1


def test_second_pass_compares_with_the_first_answer_before_replacement() -> None:
    first_a = decision(POINTS)
    first_b = decision(SIGNALS)
    labels = [
        # Text a: first said POINTS, replaced with SIGNALS; pass 2 says POINTS. A match.
        label("a", SIGNALS, 3, first_a),
        label("a", SIGNALS, 3, decision(SIGNALS, supersedes=first_a, minutes=5)),
        label("a", SIGNALS, 3, decision(POINTS, pass_=2, minutes=60)),
        # Text b: SIGNALS then pass 2 TRAINS. No match.
        label("b", SIGNALS, 3, first_b),
        label("b", SIGNALS, 3, decision(TRAINS, pass_=2, minutes=60)),
        # Text c: no second pass, not compared.
        label("c", SIGNALS, 3, decision(SIGNALS)),
    ]
    again = report.second_pass(report.collect(labels))
    assert (again.compared, again.matched) == (2, 1)
    assert "1 of 2 match (50%)" in report.render(labels)


def test_current_rules_cover_every_answered_text_and_list_the_misses() -> None:
    labels = [
        label("signal failure at bank", SIGNALS, 2, decision(SIGNALS)),
        label("points failure at bank", SIGNALS, 2, decision(POINTS)),
        # A gaps answer counts here, though never in the measured table.
        label("flooding at bank", answer=decision(rule.OTHER_CAUSE)),
        label("unanswered", SIGNALS, 20),
    ]
    rows = {r.cause: r for r in report.current_rules(report.collect(labels), PATTERNS)}
    assert set(rows) == {SIGNALS, POINTS, rule.OTHER_CAUSE}
    assert (rows[SIGNALS].answered, rows[SIGNALS].right) == (1, 1)
    assert (rows[POINTS].answered, rows[POINTS].right) == (1, 1)
    other = rows[rule.OTHER_CAUSE]
    assert (other.answered, other.right) == (1, 0)
    assert other.misses == (report.Miss("flooding at bank", rule.NO_CAUSE),)


def test_a_group_of_twelve_read_whole_is_read_in_full_but_thirteen_is_not() -> None:
    twelve = results(group_of(SIGNALS, 12, [SIGNALS] * 12))[SIGNALS]
    assert twelve.read_in_full
    assert twelve.precision == "12 of 12 (100%)"
    thirteen = results(group_of(SIGNALS, 13, [SIGNALS] * 12))[SIGNALS]
    assert not thirteen.read_in_full
    assert thirteen.precision == "12 of 12 (100%)"


def test_rendered_tables_show_too_few_not_read_and_the_misses() -> None:
    labels = (
        group_of(TRAINS, 25, [TRAINS] * 9)
        + group_of(rule.NO_CAUSE, 40, [])
        + [label("lift out of order at bank", answer=decision(rule.OTHER_CAUSE))]
    )
    text = report.render(labels)
    assert "| Faulty trains | 25 | 9 | 9 | too few (9 of 9) |" in text
    assert "| No cause given | 40 | 0 | 0 | not read |" in text
    assert "It is not a fresh accuracy figure" in text
    assert "| Other named cause | 1 | 0 |" in text
    assert "- lift out of order at bank (rules now: No cause given)" in text
    assert "No texts have been labelled yet." not in text
    assert "## Second pass" not in text


def test_second_pass_ignores_texts_outside_the_sample() -> None:
    labels = [
        label("gap", answer=decision(SIGNALS)),
        label("gap", answer=decision(POINTS, pass_=2, minutes=60)),
    ]
    assert report.second_pass(report.collect(labels)) == report.SecondPass(0, 0)


def test_answers_that_replace_each_other_in_a_loop_are_refused() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    looped = [
        Decision(a, 1, SIGNALS, "x", b, T0),
        Decision(b, 1, POINTS, "x", a, T0),
    ]
    labels = [label("a", SIGNALS, 1, d) for d in looped]
    with pytest.raises(ValueError, match="standing answers"):
        report.measured(report.collect(labels))


def test_two_first_answers_in_one_pass_are_refused() -> None:
    with pytest.raises(ValueError, match="first answers"):
        report.first([decision(SIGNALS), decision(POINTS)], 1)


def test_rows_for_one_text_must_agree_on_its_sample() -> None:
    with pytest.raises(ValueError, match="disagree on its sample"):
        report.collect([label("a", SIGNALS, 2), label("a", POINTS, 2)])


def test_percent_rounds_halves_up() -> None:
    assert report.percent(1, 8) == "13%"
    assert report.percent(1, 3) == "33%"
    assert report.percent(0, 5) == "0%"


def test_two_standing_answers_in_one_pass_are_refused() -> None:
    labels = [label("a", SIGNALS, 1, decision(SIGNALS)), label("a", SIGNALS, 1, decision(POINTS))]
    with pytest.raises(ValueError, match="standing answers"):
        report.measured(report.collect(labels))


def test_the_same_labels_in_any_order_give_the_same_bytes() -> None:
    labels = group_of(SIGNALS, 30, [SIGNALS] * 10 + [POINTS]) + [
        label("a gap * text_", answer=decision(rule.OTHER_CAUSE))
    ]
    assert report.render(labels) == report.render(list(reversed(labels)))
    assert "a gap \\* text\\_" in report.render(labels)


def test_the_committed_report_is_up_to_date() -> None:
    expected = report.render(read(LABELS))
    assert report.REPORT.read_text(encoding="utf-8") == expected, (
        "docs/data-quality/disruption-causes.md is out of date: run make review-report"
    )
