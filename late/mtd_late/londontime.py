"""London wall-clock time for the late-trip checker.

The one place outside dbt that works in London time, under ADR-022's
exception: a passenger asks in London time, and the comparison matches the
same clock time on other days (D81). Everything stored is UTC.
"""

import csv
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
# England and Wales bank holidays from gov.uk/bank-holidays.json, read on
# 25 December 2026; extend the file before its last year runs out (the
# loader warns when it loads a day past it).
BANK_HOLIDAYS = Path(__file__).parent / "data" / "bank_holidays.csv"

DayKind = Literal["weekday", "saturday", "sunday"]
# The day types of transform/seeds/day_types.csv, which go by weekday alone.
SeedDayType = Literal["mon_thu", "fri", "sat", "sun"]
ServiceHours = Mapping[str, tuple[int, int]]


class AskedTimeError(ValueError):
    """The asked time cannot be read as one moment."""

    def __init__(self, code: str, message: str, readings: tuple[datetime, ...] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.readings = readings


def readings(local: datetime) -> list[datetime]:
    """The UTC moments at which London's clocks showed this naive time: none, one or two.

    None in the hour skipped when the clocks go forward, two in the hour
    repeated when they go back.
    """
    found: list[datetime] = []
    for fold in (0, 1):
        moment = local.replace(tzinfo=LONDON, fold=fold).astimezone(UTC)
        shown = moment.astimezone(LONDON).replace(tzinfo=None)
        if shown == local and moment not in found:
            found.append(moment)
    return sorted(found)


def parse_asked_at(text: str) -> datetime:
    """The UTC moment of an asked time such as 2026-12-10T08:20.

    A time without an offset is London time. One with an offset (as the page
    offers in the repeated hour) is taken as the moment it names.
    """
    value = text.strip()
    if "T" not in value and " " not in value:
        raise AskedTimeError("bad_time", "Give a date and a time, such as 2026-12-10T08:20.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise AskedTimeError(
            "bad_time", "Give a date and a time, such as 2026-12-10T08:20."
        ) from None
    try:
        if parsed.tzinfo is not None:
            return parsed.astimezone(UTC)
        found = readings(parsed)
    except OverflowError:
        # A year 1 or 9999 time with an offset falls off the calendar in UTC.
        raise AskedTimeError(
            "bad_time", "Give a date and a time, such as 2026-12-10T08:20."
        ) from None
    if not found:
        raise AskedTimeError(
            "skipped_time",
            "London's clocks went forward at that time, so it did not happen. Try an hour later.",
        )
    if len(found) > 1:
        raise AskedTimeError(
            "ambiguous_time",
            "London's clocks went back at that time, so it happened twice. Pick one.",
            tuple(found),
        )
    return found[0]


def london(moment: datetime) -> datetime:
    return moment.astimezone(LONDON)


def london_date(moment: datetime) -> date:
    return moment.astimezone(LONDON).date()


def clock_time(moment: datetime) -> time:
    """London wall-clock time of a moment, without a zone."""
    return moment.astimezone(LONDON).time().replace(tzinfo=None)


def at_clock_time(day: date, clock: time) -> datetime | None:
    """The UTC moment London showed this clock time on this day, or None if not exactly once."""
    found = readings(datetime.combine(day, clock))
    return found[0] if len(found) == 1 else None


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """UTC start and end of a London day. London midnight always happens exactly once."""
    start = datetime.combine(day, time(0), tzinfo=LONDON).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=LONDON).astimezone(UTC)
    return start, end


def seed_day_type(day: date) -> SeedDayType:
    weekday = day.isoweekday()
    if weekday <= 4:
        return "mon_thu"
    return ("fri", "sat", "sun")[weekday - 5]


def day_kind(day: date, holidays: frozenset[date]) -> DayKind:
    """Weekday, Saturday or Sunday; a bank holiday counts as a Sunday (D81)."""
    if day in holidays or day.isoweekday() == 7:
        return "sunday"
    if day.isoweekday() == 6:
        return "saturday"
    return "weekday"


def in_service(moment: datetime, hours: ServiceHours) -> bool:
    """Inside the line's scheduled hours, as int_line_minute_status reads the seed.

    Hours are minutes from London midnight, by the weekday's day type; an end
    past 1440 runs into the next day, so the previous day's hours count too.
    """
    local = moment.astimezone(LONDON)
    minute = local.hour * 60 + local.minute
    same_day = hours.get(seed_day_type(local.date()))
    if same_day is not None and same_day[0] <= minute < same_day[1]:
        return True
    previous = hours.get(seed_day_type(local.date() - timedelta(days=1)))
    return previous is not None and previous[0] <= minute + 1440 < previous[1]


@cache
def bank_holidays(path: Path = BANK_HOLIDAYS) -> frozenset[date]:
    with path.open(newline="") as handle:
        return frozenset(date.fromisoformat(row["date"]) for row in csv.DictReader(handle))


def holidays_listed_through(holidays: frozenset[date]) -> int:
    """The last year the holiday list covers."""
    return max(day.year for day in holidays)
