"""London time: asked times, clock changes, kinds of day and service hours (D81).

In 2026 the clocks went forward at 01:00 GMT on Sunday 29 March and back at
02:00 BST on Sunday 25 October.
"""

from datetime import UTC, date, datetime, time

import pytest

from mtd_late.londontime import (
    AskedTimeError,
    at_clock_time,
    bank_holidays,
    day_bounds,
    day_kind,
    holidays_listed_through,
    in_service,
    parse_asked_at,
    seed_day_type,
)

from .helpers import HOURS


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def test_a_winter_time_is_utc() -> None:
    assert parse_asked_at("2026-12-10T08:20") == utc(2026, 12, 10, 8, 20)


def test_a_summer_time_is_an_hour_ahead_of_utc() -> None:
    assert parse_asked_at("2026-07-01T08:20") == utc(2026, 7, 1, 7, 20)


def test_a_space_works_as_well_as_a_t() -> None:
    assert parse_asked_at(" 2026-12-10 08:20 ") == utc(2026, 12, 10, 8, 20)


def test_the_skipped_hour_is_refused() -> None:
    with pytest.raises(AskedTimeError) as caught:
        parse_asked_at("2026-03-29T01:30")
    assert caught.value.code == "skipped_time"


def test_the_repeated_hour_gives_both_readings() -> None:
    with pytest.raises(AskedTimeError) as caught:
        parse_asked_at("2026-10-25T01:30")
    assert caught.value.code == "ambiguous_time"
    # 01:30 BST, then 01:30 GMT.
    assert caught.value.readings == (utc(2026, 10, 25, 0, 30), utc(2026, 10, 25, 1, 30))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-10-25T01:30+01:00", utc(2026, 10, 25, 0, 30)),
        ("2026-10-25T01:30+00:00", utc(2026, 10, 25, 1, 30)),
        ("2026-12-10T08:20Z", utc(2026, 12, 10, 8, 20)),
    ],
)
def test_a_time_with_its_offset_is_that_moment(text: str, expected: datetime) -> None:
    assert parse_asked_at(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-10",
        "yesterday",
        "2026-13-01T08:00",
        "",
        # Off the calendar once turned into UTC.
        "0001-01-01T00:00+14:00",
        "9999-12-31T23:59-14:00",
    ],
)
def test_a_bad_time_is_refused(text: str) -> None:
    with pytest.raises(AskedTimeError) as caught:
        parse_asked_at(text)
    assert caught.value.code == "bad_time"


@pytest.mark.parametrize(
    ("day", "clock", "expected"),
    [
        (date(2026, 3, 29), time(1, 30), None),
        (date(2026, 10, 25), time(1, 30), None),
        (date(2026, 3, 29), time(3, 0), utc(2026, 3, 29, 2, 0)),
        (date(2026, 10, 25), time(3, 0), utc(2026, 10, 25, 3, 0)),
        (date(2026, 10, 24), time(8, 25), utc(2026, 10, 24, 7, 25)),
        (date(2026, 10, 31), time(8, 25), utc(2026, 10, 31, 8, 25)),
    ],
)
def test_the_same_clock_time_on_another_day(
    day: date, clock: time, expected: datetime | None
) -> None:
    assert at_clock_time(day, clock) == expected


def test_clock_change_days_are_23_and_25_hours_long() -> None:
    start, end = day_bounds(date(2026, 3, 29))
    assert (start, end) == (utc(2026, 3, 29, 0, 0), utc(2026, 3, 29, 23, 0))
    start, end = day_bounds(date(2026, 10, 25))
    assert (start, end) == (utc(2026, 10, 24, 23, 0), utc(2026, 10, 26, 0, 0))


@pytest.mark.parametrize(
    ("day", "kind"),
    [
        (date(2026, 12, 10), "weekday"),
        (date(2026, 12, 12), "saturday"),
        (date(2026, 12, 13), "sunday"),
        (date(2026, 12, 25), "sunday"),  # Christmas Day, a Friday
        (date(2026, 12, 28), "sunday"),  # Boxing Day's substitute, a Monday
    ],
)
def test_kinds_of_day(day: date, kind: str) -> None:
    assert day_kind(day, bank_holidays()) == kind


def test_seed_day_types_go_by_weekday_alone() -> None:
    week = [date(2026, 12, d) for d in range(7, 14)]  # Monday to Sunday
    assert [seed_day_type(d) for d in week] == [
        "mon_thu",
        "mon_thu",
        "mon_thu",
        "mon_thu",
        "fri",
        "sat",
        "sun",
    ]


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (utc(2026, 12, 10, 8, 25), True),  # Thursday morning
        (utc(2026, 12, 8, 1, 0), True),  # Tuesday 01:00, Monday's last trains
        (utc(2026, 12, 8, 3, 0), False),  # Tuesday 03:00, no service
        (utc(2026, 12, 12, 2, 0), True),  # Saturday 02:00, Friday's Night Tube
        (utc(2026, 12, 14, 2, 0), False),  # Monday 02:00, after Sunday's last train
        (utc(2026, 7, 2, 4, 15), True),  # Thursday 05:15 BST, first trains
        (utc(2026, 7, 2, 4, 5), False),  # Thursday 05:05 BST, before them
    ],
)
def test_service_hours_include_the_previous_day_past_midnight(
    moment: datetime, expected: bool
) -> None:
    assert in_service(moment, HOURS) is expected


def test_the_holiday_list_runs_to_2029() -> None:
    holidays = bank_holidays()
    assert holidays_listed_through(holidays) == 2029
    assert date(2027, 3, 26) in holidays  # Good Friday 2027


def test_the_holiday_list_covers_next_year() -> None:
    # Fails from 1 January of the list's last year, so it is extended in time
    # (docs/runbook.md, Late-trip checker, Bank holidays).
    assert holidays_listed_through(bank_holidays()) > date.today().year
