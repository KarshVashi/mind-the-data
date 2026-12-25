"""Collection gaps: two successful polls more than 150 seconds apart, clipped to the day."""

from datetime import UTC, datetime, timedelta

from mtd_late.gaps import Gap, collection_gaps

START = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
END = datetime(2026, 12, 11, 0, 0, tzinfo=UTC)


def every_minute(first: datetime, last: datetime) -> list[datetime]:
    polls = []
    moment = first
    while moment <= last:
        polls.append(moment)
        moment += timedelta(minutes=1)
    return polls


def clock(hours: int, minutes: int, seconds: int = 0) -> datetime:
    return START + timedelta(hours=hours, minutes=minutes, seconds=seconds)


def test_polls_every_minute_leave_no_gap() -> None:
    polls = every_minute(START - timedelta(minutes=10), END + timedelta(minutes=9))
    assert collection_gaps(polls, START, END) == []


def test_six_minutes_without_a_poll_is_a_gap() -> None:
    polls = [
        p
        for p in every_minute(START - timedelta(minutes=10), END + timedelta(minutes=9))
        if not clock(8, 0) <= p < clock(8, 5)
    ]
    assert collection_gaps(polls, START, END) == [Gap(clock(7, 59), clock(8, 5))]


def test_150_seconds_is_not_a_gap_and_151_is() -> None:
    base = every_minute(START - timedelta(minutes=10), clock(8, 0))
    after = every_minute(clock(8, 2, 30), END + timedelta(minutes=9))
    assert collection_gaps(base + after, START, END) == []
    after = every_minute(clock(8, 2, 31), END + timedelta(minutes=9))
    assert collection_gaps(base + after, START, END) == [Gap(clock(8, 0), clock(8, 2, 31))]


def test_no_polls_at_all_is_one_gap_over_the_day() -> None:
    assert collection_gaps([], START, END) == [Gap(START, END)]


def test_a_gap_at_either_end_of_the_day_is_clipped_to_it() -> None:
    polls = every_minute(clock(0, 3), clock(22, 0))
    assert collection_gaps(polls, START, END) == [Gap(START, clock(0, 3)), Gap(clock(22, 0), END)]


def test_polls_outside_the_read_window_are_ignored() -> None:
    # Polls from before the margin cannot close a gap that runs into the day.
    early = [START - timedelta(minutes=30)]
    polls = early + every_minute(clock(0, 5), END + timedelta(minutes=9))
    assert collection_gaps(polls, START, END) == [Gap(START, clock(0, 5))]
