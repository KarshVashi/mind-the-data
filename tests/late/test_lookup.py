"""The answer to one question, from a real Postgres store, worked out by hand (D81).

Unless a test says otherwise, trains leave STD every 10 minutes by the London
clock from 05:30 and take 20 minutes to OXC. Asking at 08:25 on Thursday
10 December 2026 means waiting for the 08:30 and arriving at 08:50: took is
25 minutes, and so is usual on the other 13 weekdays of 1 to 18 December.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta

import pytest

from mtd_late.lookup import Answer, Refused, answer, decide, message, special_timetable

from .helpers import (
    BNK,
    BRA,
    DECEMBER_WEEKDAYS,
    EPP,
    LINE,
    LST,
    NOW,
    OXC,
    STD,
    Conn,
    add_gap,
    add_passes,
    add_status,
    add_train,
    at,
    mark_days,
    mark_loaded,
    regular_day,
    seed_line,
    twenty_minutes,
)

ASKED_DAY = date(2026, 12, 10)
MINUTES = timedelta(minutes=1)


def december(
    conn: Conn,
    *,
    run: Callable[[time], timedelta] = twenty_minutes,
    skip: Callable[[time], bool] = lambda _: False,
) -> None:
    """The made-up line, with `run` and `skip` applied to the asked day's trains only."""
    seed_line(conn)
    for day in DECEMBER_WEEKDAYS:
        if day == ASKED_DAY:
            regular_day(conn, day, run=run, skip=skip)
        else:
            regular_day(conn, day)
    mark_days(conn, DECEMBER_WEEKDAYS)


def between(first: str, last: str) -> Callable[[time], bool]:
    start, end = time.fromisoformat(first), time.fromisoformat(last)
    return lambda clock: start <= clock <= end


def ask(conn: Conn, clock: str = "08:25", day: date = ASKED_DAY, now: datetime = NOW) -> Answer:
    return answer(conn, LINE, STD, OXC, at(day, clock), now=now)


# ---- decide: the verdict from took and the comparison days, by hand -----------------


def test_fewer_than_five_comparison_days_cannot_be_judged() -> None:
    assert decide(30 * MINUTES, [20 * MINUTES] * 4) == ("not_known", "too_few_days", None, None)


def test_fifteen_whole_minutes_is_late() -> None:
    assert decide(35 * MINUTES, [20 * MINUTES] * 5) == ("late_15", None, 20 * MINUTES, 15)


def test_rounding_down_keeps_14_59_within_fifteen() -> None:
    took = 35 * MINUTES - timedelta(seconds=1)
    assert decide(took, [20 * MINUTES] * 5) == ("not_late_15", None, 20 * MINUTES, 14)


def test_the_median_of_an_even_count_is_the_middle_pair_averaged() -> None:
    compared = [m * MINUTES for m in (10, 20, 30, 40, 50, 60)]
    assert decide(50 * MINUTES, compared) == ("late_15", None, 35 * MINUTES, 15)


def test_quicker_than_usual_is_not_late() -> None:
    assert decide(10 * MINUTES, [20 * MINUTES] * 5) == ("not_late_15", None, 20 * MINUTES, -10)


# ---- normal service ---------------------------------------------------------------


def test_a_normal_trip_is_within_fifteen_minutes(conn: Conn) -> None:
    december(conn)
    result = ask(conn)
    assert result.verdict == "not_late_15"
    assert result.took == 25 * MINUTES
    assert result.usual == 25 * MINUTES
    assert result.late_minutes == 0
    assert result.compared_days == 13
    assert result.arrived_at == at(ASKED_DAY, "08:50")
    assert result.data_to == date(2026, 12, 18)


def test_a_train_leaving_at_the_asked_minute_counts(conn: Conn) -> None:
    december(conn)
    result = ask(conn, "08:30")
    assert (result.took, result.usual) == (20 * MINUTES, 20 * MINUTES)


def test_an_outbound_trip_uses_outbound_passes(conn: Conn) -> None:
    seed_line(conn)
    for day in DECEMBER_WEEKDAYS:
        for number, clock in enumerate(("08:20", "08:30", "08:40")):
            leaves = at(day, clock)
            add_passes(
                conn,
                f"{day:%d}-{number}",
                "outbound",
                [(OXC, leaves), (BNK, leaves + 5 * MINUTES), (STD, leaves + 15 * MINUTES)],
            )
    # An inbound train at OXC must not count for a trip towards STD.
    add_passes(conn, "wrong-way", "inbound", [(OXC, at(ASKED_DAY, "08:26"))])
    mark_days(conn, DECEMBER_WEEKDAYS)
    result = answer(conn, LINE, OXC, STD, at(ASKED_DAY, "08:25"), now=NOW)
    assert result.verdict == "not_late_15"
    assert result.took == 20 * MINUTES


# ---- delays, suspensions and odd trains ---------------------------------------------


def test_a_suspension_is_late(conn: Conn) -> None:
    # No train leaves STD from 08:30 to 09:00; the 09:10 arrives at 09:30.
    december(conn, skip=between("08:30", "09:00"))
    result = ask(conn)
    assert result.verdict == "late_15"
    assert result.took == 65 * MINUTES
    assert result.usual == 25 * MINUTES
    assert result.late_minutes == 40


def test_slow_trains_are_late(conn: Conn) -> None:
    def slow_until_nine(clock: time) -> timedelta:
        return 60 * MINUTES if time(8, 0) <= clock <= time(9, 0) else 20 * MINUTES

    december(conn, run=slow_until_nine)
    result = ask(conn)
    # The 08:30 arrives at 09:30; so does the 09:10, at its normal speed.
    assert result.took == 65 * MINUTES
    assert (result.verdict, result.late_minutes) == ("late_15", 40)


def test_no_train_within_ninety_minutes(conn: Conn) -> None:
    december(conn, skip=between("08:30", "10:30"))
    # T + 90 minutes is 09:55, and the window excludes it.
    add_train(conn, "at-the-limit", at(ASKED_DAY, "09:55"), 20 * MINUTES)
    result = ask(conn)
    assert result.verdict == "no_train"
    assert result.took is None


def test_the_last_minute_of_the_window_counts(conn: Conn) -> None:
    december(conn, skip=between("08:30", "10:30"))
    add_train(conn, "just-in", at(ASKED_DAY, "09:54"), 20 * MINUTES)
    result = ask(conn)
    # It leaves at 09:54 and arrives at 10:14, 109 minutes after 08:25.
    assert result.took == 109 * MINUTES
    assert (result.verdict, result.late_minutes) == ("late_15", 84)


def test_a_train_that_turns_back_before_the_second_station_does_not_count(conn: Conn) -> None:
    december(conn, skip=between("08:30", "10:30"))
    add_passes(
        conn,
        "turns-back",
        "inbound",
        [
            (STD, at(ASKED_DAY, "08:30")),
            (LST, at(ASKED_DAY, "08:35")),
            (BNK, at(ASKED_DAY, "08:40")),
        ],
    )
    add_passes(
        conn,
        "turns-back",
        "outbound",
        [
            (BNK, at(ASKED_DAY, "08:50")),
            (LST, at(ASKED_DAY, "08:55")),
            (STD, at(ASKED_DAY, "09:00")),
        ],
    )
    assert ask(conn).verdict == "no_train"


def test_a_vehicle_that_comes_round_again_is_not_joined_to_its_earlier_lap(conn: Conn) -> None:
    december(conn, skip=between("08:30", "10:30"))
    # It leaves STD at 08:30, turns back at BNK, and is back at STD at 10:00,
    # after the window, reaching OXC at 10:20. Joining 08:30 to 10:20 would
    # call it a 115-minute trip.
    add_passes(
        conn,
        "laps",
        "inbound",
        [
            (STD, at(ASKED_DAY, "08:30")),
            (BNK, at(ASKED_DAY, "08:40")),
            (STD, at(ASKED_DAY, "10:00")),
            (OXC, at(ASKED_DAY, "10:20")),
        ],
    )
    assert ask(conn).verdict == "no_train"


# ---- collection gaps and missing data ----------------------------------------------


def test_a_gap_before_the_arrival_is_not_known(conn: Conn) -> None:
    december(conn)
    add_gap(conn, at(ASKED_DAY, "08:40"), at(ASKED_DAY, "08:45"))
    result = ask(conn)
    assert (result.verdict, result.reason) == ("not_known", "collection_gap")


def test_a_gap_after_the_arrival_does_not_matter(conn: Conn) -> None:
    december(conn)
    add_gap(conn, at(ASKED_DAY, "08:50"), at(ASKED_DAY, "08:55"))
    assert ask(conn).verdict == "not_late_15"


def test_a_gap_is_checked_before_saying_no_train(conn: Conn) -> None:
    december(conn, skip=between("08:30", "10:30"))
    add_gap(conn, at(ASKED_DAY, "10:00"), at(ASKED_DAY, "10:05"))
    result = ask(conn)
    assert (result.verdict, result.reason) == ("not_known", "collection_gap")


def test_a_comparison_day_with_a_gap_is_left_out(conn: Conn) -> None:
    december(conn)
    add_gap(conn, at(date(2026, 12, 3), "08:40"), at(date(2026, 12, 3), "08:45"))
    assert ask(conn).compared_days == 12


def test_a_day_not_loaded_is_not_known(conn: Conn) -> None:
    december(conn)
    result = ask(conn, day=date(2026, 12, 21))
    assert (result.verdict, result.reason) == ("not_known", "not_loaded")
    assert result.data_to == date(2026, 12, 18)


def test_the_window_must_not_run_into_a_day_not_loaded(conn: Conn) -> None:
    december(conn)
    # Friday 18 December is loaded, but 23:00 + 3 h 30 runs into Saturday.
    result = ask(conn, "23:00", day=date(2026, 12, 18))
    assert result.reason == "not_loaded"


def test_outside_service_hours_is_not_known(conn: Conn) -> None:
    december(conn)
    result = ask(conn, "03:00", day=date(2026, 12, 8))
    assert (result.verdict, result.reason) == ("not_known", "outside_service_hours")


def test_too_few_comparison_days_is_not_known_but_keeps_took(conn: Conn) -> None:
    seed_line(conn)
    days = (date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9), ASKED_DAY, date(2026, 12, 11))
    for day in days:
        regular_day(conn, day)
    mark_days(conn, days)
    result = ask(conn)
    assert (result.verdict, result.reason) == ("not_known", "too_few_days")
    assert result.took == 25 * MINUTES
    assert result.compared_days == 4


# ---- strikes and kinds of day -------------------------------------------------------


def test_strike_days_are_left_out_of_usual(conn: Conn) -> None:
    december(conn)
    conn.execute(
        "update load_run set is_strike = true where london_date = %s", (date(2026, 12, 3),)
    )
    assert ask(conn).compared_days == 12


def test_a_strike_day_gets_a_verdict_and_says_so(conn: Conn) -> None:
    december(conn, skip=between("08:30", "09:00"))
    conn.execute("update load_run set is_strike = true where london_date = %s", (ASKED_DAY,))
    result = ask(conn)
    assert (result.verdict, result.strike_day) == ("late_15", True)


def test_weekdays_compare_with_weekdays_only(conn: Conn) -> None:
    december(conn)
    for saturday in (date(2026, 12, 5), date(2026, 12, 12)):
        regular_day(conn, saturday, run=lambda _: 60 * MINUTES)
        mark_loaded(conn, saturday)
    result = ask(conn)
    assert (result.compared_days, result.usual) == (13, 25 * MINUTES)


def test_a_bank_holiday_compares_as_a_sunday(conn: Conn) -> None:
    seed_line(conn)
    sundays = [date(2026, 11, 8) + timedelta(weeks=n) for n in range(7)]  # 8 Nov to 20 Dec
    holidays = [date(2026, 12, 28)]
    weekdays = [date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)]
    for day in sundays + holidays + weekdays:
        regular_day(conn, day)
        mark_loaded(conn, day)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    result = ask(conn, day=date(2026, 12, 20), now=now)
    # Six other Sundays and the 28 December holiday; the weekdays are not compared.
    assert result.compared_days == 7


# ---- Christmas and New Year ---------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "clock", "special"),
    [
        (date(2026, 12, 23), "23:30", False),
        # The small hours of the 24th belong to the 23rd's service.
        (date(2026, 12, 24), "04:59", False),
        (date(2026, 12, 24), "05:00", True),
        (date(2026, 12, 25), "12:00", True),
        (date(2026, 12, 26), "07:30", True),
        # The night after Boxing Day, when the Night Tube would usually run, counts with it.
        (date(2026, 12, 27), "04:59", True),
        (date(2026, 12, 27), "05:00", False),
        # The Boxing Day bank holiday on Monday 28th is an ordinary Sunday service.
        (date(2026, 12, 28), "08:00", False),
        (date(2026, 12, 30), "23:59", False),
        (date(2026, 12, 31), "05:00", True),
        (date(2027, 1, 1), "12:00", True),
        (date(2027, 1, 2), "04:59", True),
        (date(2027, 1, 2), "05:00", False),
    ],
)
def test_christmas_and_new_year_service_days(day: date, clock: str, special: bool) -> None:
    assert special_timetable(at(day, clock)) is special


def test_a_question_on_boxing_day_cannot_be_judged(conn: Conn) -> None:
    december(conn)
    for day in (date(2026, 12, 26), date(2026, 12, 27)):
        regular_day(conn, day, run=lambda _: 60 * MINUTES)
        mark_loaded(conn, day)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    result = ask(conn, clock="07:30", day=date(2026, 12, 26), now=now)
    assert (result.verdict, result.reason) == ("not_known", "special_timetable")
    assert result.took is None
    assert "special timetable over Christmas and New Year" in message(result)


def test_the_night_after_boxing_day_is_left_out_of_usual(conn: Conn) -> None:
    seed_line(conn)
    sundays = [date(2026, 11, 8) + timedelta(weeks=n) for n in range(7)]  # 8 Nov to 20 Dec
    for day in [*sundays, date(2026, 12, 27)]:
        regular_day(conn, day, first="04:00")
        mark_loaded(conn, day)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    early = ask(conn, clock="04:25", day=date(2026, 12, 20), now=now)
    later = ask(conn, clock="10:25", day=date(2026, 12, 20), now=now)
    # Six other Sundays either way; Sunday 27 December joins them only from 05:00.
    assert (early.compared_days, later.compared_days) == (6, 7)


def test_christmas_days_are_left_out_of_usual(conn: Conn) -> None:
    december(conn)
    # Christmas Eve is a weekday, with every train taking an hour.
    regular_day(conn, date(2026, 12, 24), run=lambda _: 60 * MINUTES)
    mark_loaded(conn, date(2026, 12, 24))
    result = ask(conn)
    assert (result.compared_days, result.usual) == (13, 25 * MINUTES)


# ---- clock changes ----------------------------------------------------------------


def forty_from_eight(clock: time) -> timedelta:
    """Trains take 40 minutes from 08:00 London time, 20 before: a peak by the clock."""
    return 40 * MINUTES if clock >= time(8, 0) else 20 * MINUTES


def test_summer_time_compares_by_the_london_clock_after_the_spring_change(conn: Conn) -> None:
    seed_line(conn)
    saturdays = [date(2026, 2, 28) + timedelta(weeks=n) for n in range(8)]  # 28 Feb to 18 Apr
    for day in saturdays:
        regular_day(conn, day, run=forty_from_eight)
        mark_loaded(conn, day)
    now = datetime(2026, 4, 20, 11, 0, tzinfo=UTC)
    result = ask(conn, day=date(2026, 4, 4), now=now)
    # 08:25 BST: the 08:30 takes 40 minutes on every Saturday, GMT or BST.
    # Matching 07:25 UTC instead would find the 20-minute trains on GMT days.
    assert result.took == 45 * MINUTES
    assert (result.verdict, result.usual, result.compared_days) == (
        "not_late_15",
        45 * MINUTES,
        7,
    )


def test_winter_time_compares_by_the_london_clock_after_the_autumn_change(conn: Conn) -> None:
    seed_line(conn)
    saturdays = [date(2026, 9, 26) + timedelta(weeks=n) for n in range(8)]  # 26 Sep to 14 Nov
    for day in saturdays:
        regular_day(conn, day, run=forty_from_eight)
        mark_loaded(conn, day)
    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    result = ask(conn, day=date(2026, 11, 7), now=now)
    assert (result.took, result.usual, result.compared_days) == (
        45 * MINUTES,
        45 * MINUTES,
        7,
    )


def night_sundays(conn: Conn, sundays: list[date]) -> None:
    for day in sundays:
        regular_day(conn, day, first="00:00", last="05:00")
        mark_loaded(conn, day)


def test_the_repeated_hour_drops_the_autumn_change_day_from_usual(conn: Conn) -> None:
    seed_line(conn)
    sundays = [date(2026, 9, 27) + timedelta(weeks=n) for n in range(8)]  # 27 Sep to 15 Nov
    night_sundays(conn, sundays)
    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    # Sunday 1 November 01:30 GMT, on Saturday's Night Tube hours.
    result = ask(conn, "01:30", day=date(2026, 11, 1), now=now)
    # Seven other Sundays, less 25 October, when 01:30 happened twice.
    assert result.compared_days == 6
    assert (result.took, result.usual) == (20 * MINUTES, 20 * MINUTES)


def test_the_skipped_hour_drops_the_spring_change_day_from_usual(conn: Conn) -> None:
    seed_line(conn)
    sundays = [date(2026, 3, 8) + timedelta(weeks=n) for n in range(6)]  # 8 Mar to 12 Apr
    night_sundays(conn, sundays)
    now = datetime(2026, 4, 15, 11, 0, tzinfo=UTC)
    result = ask(conn, "01:30", day=date(2026, 4, 12), now=now)
    # Five other Sundays, less 29 March, when 01:30 never happened.
    assert result.compared_days == 4
    assert result.reason == "too_few_days"


def test_a_trip_across_the_autumn_change_is_measured_in_real_minutes(conn: Conn) -> None:
    seed_line(conn)
    mark_loaded(conn, date(2026, 10, 25))
    # Asked at 01:50 BST (00:50 UTC). The train leaves at 01:55 BST and
    # arrives 20 minutes later, at 01:15 GMT: by the wall clock, 35 minutes
    # before it was asked about.
    asked = datetime(2026, 10, 25, 0, 50, tzinfo=UTC)
    add_train(conn, "across", datetime(2026, 10, 25, 0, 55, tzinfo=UTC), 20 * MINUTES)
    result = answer(conn, LINE, STD, OXC, asked, now=datetime(2026, 11, 1, 12, 0, tzinfo=UTC))
    assert result.took == 25 * MINUTES
    assert result.arrived_at == datetime(2026, 10, 25, 1, 15, tzinfo=UTC)


# ---- what TfL said ---------------------------------------------------------------------


def test_tfl_said_is_quoted_in_order_and_merged(conn: Conn) -> None:
    december(conn, skip=between("08:30", "09:00"))
    reason = "Central Line: Severe delays due to a signal failure at Bank."
    add_status(conn, at(ASKED_DAY, "06:00"), at(ASKED_DAY, "08:40"))
    add_status(conn, at(ASKED_DAY, "08:40"), at(ASKED_DAY, "09:00"), "Severe Delays", reason)
    add_status(conn, at(ASKED_DAY, "09:00"), at(ASKED_DAY, "11:00"), "Severe Delays", reason)
    result = ask(conn)
    assert [(s.status, s.reason) for s in result.tfl_said] == [
        ("Good Service", None),
        ("Severe Delays", reason),
    ]
    assert result.tfl_said[1].ends_at == at(ASKED_DAY, "11:00")
    assert result.status_not_recorded is False


def test_tfl_said_is_trimmed(conn: Conn) -> None:
    december(conn)
    add_status(
        conn,
        at(ASKED_DAY, "06:00"),
        at(ASKED_DAY, "11:00"),
        "Minor Delays ",
        "Central Line: Minor delays  due to train cancellations. ",
    )
    assert [(s.status, s.reason) for s in ask(conn).tfl_said] == [
        ("Minor Delays", "Central Line: Minor delays due to train cancellations."),
    ]


def test_runs_that_differ_only_in_spacing_merge(conn: Conn) -> None:
    december(conn)
    add_status(
        conn, at(ASKED_DAY, "06:00"), at(ASKED_DAY, "08:40"), "Minor Delays", "Signal failure. "
    )
    add_status(
        conn, at(ASKED_DAY, "08:40"), at(ASKED_DAY, "11:00"), "Minor Delays", "Signal failure."
    )
    said = ask(conn).tfl_said
    assert [(s.status, s.reason) for s in said] == [("Minor Delays", "Signal failure.")]
    assert said[0].ends_at == at(ASKED_DAY, "11:00")


def test_a_blank_reason_is_no_reason(conn: Conn) -> None:
    december(conn)
    add_status(conn, at(ASKED_DAY, "06:00"), at(ASKED_DAY, "11:00"), "Good Service", "  ")
    assert [(s.status, s.reason) for s in ask(conn).tfl_said] == [("Good Service", None)]


def test_status_not_recorded_is_said(conn: Conn) -> None:
    december(conn)
    add_status(conn, at(ASKED_DAY, "06:00"), at(ASKED_DAY, "08:30"))
    add_status(conn, at(ASKED_DAY, "08:30"), at(ASKED_DAY, "08:45"), missing=True)
    result = ask(conn)
    assert [s.status for s in result.tfl_said] == ["Good Service"]
    assert result.status_not_recorded is True


def test_no_status_at_all_is_not_recorded(conn: Conn) -> None:
    december(conn)
    result = ask(conn)
    assert (result.tfl_said, result.status_not_recorded) == ((), True)


# ---- questions that are refused ------------------------------------------------------


@pytest.mark.parametrize(
    ("line_id", "from_id", "to_id", "status", "code"),
    [
        ("nope", STD, OXC, 404, "unknown_line"),
        (LINE, "XXX", OXC, 404, "unknown_station"),
        (LINE, STD, STD, 422, "same_station"),
        (LINE, EPP, OXC, 422, "end_of_line"),
        (LINE, BNK, BRA, 422, "no_direct_train"),
    ],
)
def test_trips_that_are_refused(
    conn: Conn, line_id: str, from_id: str, to_id: str, status: int, code: str
) -> None:
    december(conn)
    with pytest.raises(Refused) as caught:
        answer(conn, line_id, from_id, to_id, at(ASKED_DAY, "08:25"), now=NOW)
    assert (caught.value.status, caught.value.code) == (status, code)


@pytest.mark.parametrize(
    ("asked", "code"),
    [
        (NOW + timedelta(minutes=1), "future"),
        (NOW - timedelta(days=28, minutes=1), "too_old"),
    ],
)
def test_times_that_are_refused(conn: Conn, asked: datetime, code: str) -> None:
    december(conn)
    with pytest.raises(Refused) as caught:
        answer(conn, LINE, STD, OXC, asked, now=NOW)
    assert (caught.value.status, caught.value.code) == (422, code)


# ---- the edges of the rules ------------------------------------------------------------


def test_arriving_exactly_two_hours_after_leaving_is_too_slow(conn: Conn) -> None:
    december(conn, skip=between("08:30", "11:00"))
    leaves = at(ASKED_DAY, "08:30")
    add_passes(conn, "crawl", "inbound", [(STD, leaves), (OXC, leaves + timedelta(hours=2))])
    assert ask(conn).verdict == "no_train"


def test_arriving_a_second_inside_two_hours_counts(conn: Conn) -> None:
    december(conn, skip=between("08:30", "11:00"))
    leaves = at(ASKED_DAY, "08:30")
    arrives = leaves + timedelta(hours=2, seconds=-1)
    add_passes(conn, "crawl", "inbound", [(STD, leaves), (OXC, arrives)])
    assert ask(conn).took == timedelta(hours=2, minutes=4, seconds=59)


def test_a_later_pass_at_the_first_station_starts_the_trip(conn: Conn) -> None:
    december(conn, skip=between("08:30", "10:30"))
    # Round again inside the 90 minutes: the 09:30 pass is the trip that arrives.
    add_passes(
        conn,
        "laps",
        "inbound",
        [
            (STD, at(ASKED_DAY, "08:30")),
            (STD, at(ASKED_DAY, "09:30")),
            (OXC, at(ASKED_DAY, "09:50")),
        ],
    )
    assert ask(conn).took == 85 * MINUTES


def test_a_comparison_day_whose_window_runs_into_a_day_not_loaded_is_left_out(
    conn: Conn,
) -> None:
    december(conn)
    # 21:00 + 3 h 30 is past midnight. Each Friday's window runs into an
    # unloaded Saturday, so the three Fridays drop out of the 13 other weekdays.
    assert ask(conn, "21:00").compared_days == 10


def test_the_comparison_window_is_the_56_days_before_today(conn: Conn) -> None:
    seed_line(conn)
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)  # today is Wednesday 16 December
    days = [
        date(2026, 10, 20),  # 57 days before today: too old
        date(2026, 10, 21),  # 56 days before today: counts
        date(2026, 12, 7),
        date(2026, 12, 8),
        date(2026, 12, 9),
        date(2026, 12, 10),
        date(2026, 12, 14),  # the day asked about
        date(2026, 12, 16),  # today: never compared
    ]
    for day in days:
        regular_day(conn, day)
    mark_days(conn, days)
    assert ask(conn, day=date(2026, 12, 14), now=now).compared_days == 5


def test_a_trip_possible_in_both_directions_takes_the_first_arrival(conn: Conn) -> None:
    december(conn)
    # As on a loop: an outbound route also runs from STD to OXC.
    conn.execute(
        "insert into route_stop (line_id, direction, route_ordinal, stop_sequence, station_id)"
        " values (%s, 'outbound', 3, 1, %s), (%s, 'outbound', 3, 2, %s)",
        (LINE, STD, LINE, OXC),
    )
    add_passes(
        conn, "loop", "outbound", [(STD, at(ASKED_DAY, "08:27")), (OXC, at(ASKED_DAY, "08:42"))]
    )
    result = ask(conn)
    assert result.took == 17 * MINUTES
    assert (result.verdict, result.usual) == ("not_late_15", 25 * MINUTES)


def test_planned_and_unplanned_runs_are_said_apart(conn: Conn) -> None:
    december(conn)
    works = "Part closure for engineering works."
    add_status(
        conn, at(ASKED_DAY, "08:00"), at(ASKED_DAY, "08:40"), "Part Closure", works, planned=True
    )
    add_status(conn, at(ASKED_DAY, "08:40"), at(ASKED_DAY, "09:00"), "Part Closure", works)
    assert [s.is_planned for s in ask(conn).tfl_said] == [True, False]


# ---- the refund outlook, for a trip 15 minutes or more longer than usual --------------


def slow_morning(clock: time) -> timedelta:
    """The asked day's trains between 08:00 and 09:00 take 45 minutes, not 20."""
    return 45 * MINUTES if time(8, 0) <= clock <= time(9, 0) else 20 * MINUTES


def test_a_signal_failure_makes_a_refund_likely(conn: Conn) -> None:
    december(conn, run=slow_morning)
    add_status(
        conn,
        at(ASKED_DAY, "08:10"),
        at(ASKED_DAY, "09:30"),
        "Severe Delays",
        "Central Line: Severe delays while we fix a signal failure at Queensway.",
        cause="Signal failures",
    )
    result = ask(conn)
    assert (result.verdict, result.late_minutes) == ("late_15", 25)
    assert result.refund is not None
    assert result.refund.outlook == "likely"
    assert "signal failures" in result.refund.because
    assert result.refund.refund_minutes == 15


def test_a_customer_taken_ill_makes_a_refund_unlikely(conn: Conn) -> None:
    december(conn, run=slow_morning)
    add_status(
        conn,
        at(ASKED_DAY, "08:10"),
        at(ASKED_DAY, "09:30"),
        "Minor Delays",
        "Central Line: Minor delays due to a customer taken ill at Bank.",
        cause="Customer incidents and illness",
    )
    refund = ask(conn).refund
    assert refund is not None and refund.outlook == "unlikely"


def test_a_good_service_status_gives_nothing_to_go_on(conn: Conn) -> None:
    december(conn, run=slow_morning)
    add_status(conn, at(ASKED_DAY, "05:00"), at(ASKED_DAY, "23:00"))
    refund = ask(conn).refund
    assert refund is not None and refund.outlook == "unclear"
    assert "no problem" in refund.because


def test_a_line_with_a_30_minute_rule_says_so(conn: Conn) -> None:
    december(conn, run=slow_morning)
    conn.execute("update line set line_name = 'Elizabeth line', refund_minutes = 30")
    add_status(
        conn,
        at(ASKED_DAY, "08:10"),
        at(ASKED_DAY, "09:30"),
        "Severe Delays",
        "Severe delays while we fix a signal failure.",
        cause="Signal failures",
    )
    result = ask(conn)
    assert result.line_name == "Elizabeth line"
    assert result.refund is not None
    assert result.refund.outlook == "unlikely"
    assert result.refund.because == (
        "On the Elizabeth line, TfL refunds only delays of 30 minutes or more."
    )


def test_a_trip_within_fifteen_minutes_has_no_refund_outlook(conn: Conn) -> None:
    december(conn)
    result = ask(conn)
    assert result.verdict == "not_late_15"
    assert result.refund is None


def test_the_line_is_named_for_sentences(conn: Conn) -> None:
    december(conn)
    assert ask(conn).line_name == "Central line"


def test_a_line_without_a_row_is_unknown(conn: Conn) -> None:
    december(conn)
    conn.execute("delete from line")
    with pytest.raises(Refused) as refused:
        ask(conn)
    assert refused.value.code == "unknown_line"


# ---- past London midnight, the session's time zone, and lines not shown ----------------


def test_a_trip_that_arrives_after_midnight_reads_the_next_days_trains(conn: Conn) -> None:
    # Trains every 10 minutes until 23:50 take 20 minutes, so asking at 23:45 means the
    # 23:50, arriving at 00:10 on the next London day: took 25. On Mondays to Thursdays
    # the next day is a loaded weekday too, so they compare; Fridays do not (Saturday is
    # not loaded). Without the next day's rows there would be no arrival: "no train".
    seed_line(conn)
    for day in DECEMBER_WEEKDAYS:
        regular_day(conn, day, last="23:50")
    mark_days(conn, DECEMBER_WEEKDAYS)
    result = ask(conn, clock="23:45")
    assert result.arrived_at == at(date(2026, 12, 11), "00:10")
    assert result.took == 25 * MINUTES
    assert (result.verdict, result.usual) == ("not_late_15", 25 * MINUTES)
    # The Mondays to Thursdays of 1 to 17 December other than the asked day:
    # 1, 2, 3, 7, 8, 9, 14, 15, 16 and 17.
    assert result.compared_days == 10


def test_passes_are_placed_right_whatever_the_sessions_time_zone(conn: Conn) -> None:
    # 25 October 2026: London's clocks go back at 02:00 BST. Ten hours after London
    # midnight (23:00 UTC on the 24th) is 09:00 UTC, not 10:00.
    from mtd_late.londontime import day_bounds
    from mtd_late.lookup import sightings

    day = date(2026, 10, 25)
    start, _ = day_bounds(day)
    conn.execute(
        "insert into station_day (line_id, direction, station_id, london_date, day_start,"
        " seconds, vehicles) values (%s, 'inbound', %s, %s, %s, array[36000], array['1'])",
        (LINE, STD, day, start),
    )
    conn.execute("set timezone = 'Europe/London'")
    try:
        seen = sightings(conn, LINE, ["inbound"], [STD], [day])
    finally:
        conn.execute("set timezone = 'UTC'")
    assert seen[("inbound", STD)] == [(datetime(2026, 10, 25, 9, 0, tzinfo=UTC), "1")]


def test_a_line_not_shown_is_unknown(conn: Conn) -> None:
    december(conn)
    with pytest.raises(Refused) as refused:
        answer(conn, LINE, STD, OXC, at(ASKED_DAY, "08:25"), now=NOW, shown={"jubilee"})
    assert refused.value.code == "unknown_line"
    assert answer(conn, LINE, STD, OXC, at(ASKED_DAY, "08:25"), now=NOW, shown={LINE})


def test_lines_lists_only_lines_with_a_day_loaded_and_shown(conn: Conn) -> None:
    from mtd_late.lookup import lines

    december(conn)
    conn.execute(
        "insert into line values ('jubilee', 'Jubilee', 'tube', 15);"
        " insert into station values ('jubilee', 'J1', 'Bond Street', false, 1)"
    )
    assert [line.line_id for line in lines(conn)] == [LINE]
    conn.execute(
        "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
        " status_intervals, poll_gaps, source_commit)"
        " values ('jubilee', '2026-12-10', 'weekday', false, 0, 0, 0, 'test')"
    )
    assert [line.line_id for line in lines(conn)] == [LINE, "jubilee"]
    assert [line.line_id for line in lines(conn, {"jubilee"})] == ["jubilee"]


def test_a_line_with_no_day_loaded_is_unknown_once_shown_is_given(conn: Conn) -> None:
    from mtd_late.lookup import line_info

    conn.execute("insert into line values ('jubilee', 'Jubilee', 'tube', 15)")
    assert line_info(conn, "jubilee").name == "Jubilee"
    with pytest.raises(Refused) as refused:
        line_info(conn, "jubilee", {"jubilee"})
    assert refused.value.code == "unknown_line"
    conn.execute(
        "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
        " status_intervals, poll_gaps, source_commit)"
        " values ('jubilee', '2026-12-10', 'weekday', false, 0, 0, 0, 'test')"
    )
    assert line_info(conn, "jubilee", {"jubilee"}).name == "Jubilee"
