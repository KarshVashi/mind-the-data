"""Answer one question from the store: how long the trip took and how long it usually takes.

D81 defines every rule here. The service never infers a pass: it follows the
trains dbt saw at each station and takes a median.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from math import floor
from statistics import median
from typing import Literal

import psycopg
from psycopg.rows import TupleRow

from mtd_late.causes import Disruption, RefundOutlook, refund_outlook
from mtd_late.londontime import at_clock_time, clock_time, in_service, london, london_date

Conn = psycopg.Connection[TupleRow]
Verdict = Literal["late_15", "not_late_15", "no_train", "not_known"]
Reason = Literal[
    "not_loaded", "special_timetable", "outside_service_hours", "collection_gap", "too_few_days"
]

# A train must leave the first station within this of the time asked...
HORIZON = timedelta(minutes=90)
# ...and reach the second within this of leaving.
RIDE_LIMIT = timedelta(hours=2)
WINDOW = HORIZON + RIDE_LIMIT
ASK_BACK = timedelta(days=28)
COMPARE_DAYS = 56
MIN_COMPARED = 5
# TfL runs special timetables over Christmas and New Year: Christmas Eve closes early,
# Christmas Day has no service, Boxing Day starts late with no Night Tube after it, and
# New Year's Eve runs all night. An ordinary day is no guide to those, so they are neither
# answered nor compared with (D81, amended 2026-12-29). A service day runs from 05:00 to
# 05:00, so the small hours after each of these days count with it. The dates are the
# same every year; Easter and other bank holidays keep a Sunday service and stay out.
SPECIAL_DAYS = frozenset({(12, 24), (12, 25), (12, 26), (12, 31), (1, 1)})
SERVICE_DAY_STARTS = timedelta(hours=5)
LATE_MINUTES = 15
MINUTE = timedelta(minutes=1)


class Refused(Exception):
    """A question the checker will not answer: an unknown line or station, or a bad trip or time."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class StationInfo:
    station_id: str
    name: str
    is_terminus: bool
    line_order: int


@dataclass(frozen=True)
class LineInfo:
    line_id: str
    name: str
    refund_minutes: int | None

    @property
    def label(self) -> str:
        """The name for a sentence: "the Central line", "the Elizabeth line", "the DLR"."""
        if self.name.lower().endswith(" line") or self.name in ("DLR", "Tram"):
            return self.name
        return f"{self.name} line"


@dataclass(frozen=True)
class Said:
    starts_at: datetime
    ends_at: datetime
    status: str | None
    reason: str | None
    is_planned: bool | None
    cause: str | None = None


@dataclass(frozen=True)
class Answer:
    line_id: str
    from_station: StationInfo
    to_station: StationInfo
    asked_at: datetime
    verdict: Verdict
    reason: Reason | None = None
    took: timedelta | None = None
    usual: timedelta | None = None
    compared_days: int = 0
    late_minutes: int | None = None
    arrived_at: datetime | None = None
    tfl_said: tuple[Said, ...] = ()
    status_not_recorded: bool = False
    strike_day: bool = False
    day_kind: str | None = None
    data_to: date | None = None
    data_from: date | None = None
    line_name: str = ""
    refund: RefundOutlook | None = None


GAPS_SQL = """
select
    windows.ordinal,
    exists (
        select 1
        from poll_gap as gaps
        where
            gaps.line_id = %(line_id)s
            and gaps.starts_at < windows.ends_at
            and gaps.ends_at > windows.starts_at
    ) as gapped
from unnest(%(starts)s::timestamptz [], %(ends)s::timestamptz [])
    with ordinality as windows (starts_at, ends_at, ordinal)
order by windows.ordinal
"""


def lines(conn: Conn, shown: Collection[str] | None = None) -> list[LineInfo]:
    """The lines with stations and at least one day loaded, by name; only `shown` ones if given.

    A line being filled for the first time stays off the list until a day is in,
    so the picker never offers a line where every answer is "not loaded".
    """
    rows = conn.execute(
        "select line.line_id, line.line_name, line.refund_minutes from line"
        " where exists (select 1 from station where station.line_id = line.line_id)"
        " and exists (select 1 from load_run where load_run.line_id = line.line_id)"
        " order by line.line_name"
    ).fetchall()
    found = [LineInfo(str(r[0]), str(r[1]), None if r[2] is None else int(r[2])) for r in rows]
    return [line for line in found if shown is None or line.line_id in shown]


def _has_loaded_day(conn: Conn, line_id: str) -> bool:
    return (
        conn.execute("select 1 from load_run where line_id = %s limit 1", (line_id,)).fetchone()
        is not None
    )


def line_info(conn: Conn, line_id: str, shown: Collection[str] | None = None) -> LineInfo:
    """One line's details. With `shown` given, a line answers only while listed there and
    once its first day is loaded, the same rule as `lines`, so the page, /lines, the
    stations and the trips agree between a line's first load and its first day."""
    row = conn.execute(
        "select line_name, refund_minutes,"
        " exists (select 1 from load_run where load_run.line_id = line.line_id)"
        " from line where line_id = %s",
        (line_id,),
    ).fetchone()
    if row is None or (shown is not None and (line_id not in shown or not row[2])):
        raise Refused(404, "unknown_line", "The checker does not cover that line.")
    return LineInfo(line_id, str(row[0]), None if row[1] is None else int(row[1]))


def line_stations(conn: Conn, line_id: str) -> list[StationInfo]:
    rows = conn.execute(
        "select station_id, station_name, is_terminus, line_order from station"
        " where line_id = %s order by line_order",
        (line_id,),
    ).fetchall()
    if not rows:
        raise Refused(404, "unknown_line", "The checker does not cover that line.")
    return [StationInfo(str(r[0]), str(r[1]), bool(r[2]), int(r[3])) for r in rows]


def trip_directions(conn: Conn, line_id: str, from_id: str, to_id: str) -> tuple[str, ...]:
    """The directions in which one of the line's routes lists from_id before to_id."""
    rows = conn.execute(
        "select distinct a.direction from route_stop as a"
        " inner join route_stop as b"
        " on a.line_id = b.line_id and a.direction = b.direction"
        " and a.route_ordinal = b.route_ordinal"
        " where a.line_id = %s and a.station_id = %s and b.station_id = %s"
        " and a.stop_sequence < b.stop_sequence order by 1",
        (line_id, from_id, to_id),
    ).fetchall()
    return tuple(str(r[0]) for r in rows)


def check_trip(
    conn: Conn, line_id: str, from_id: str, to_id: str
) -> tuple[StationInfo, StationInfo, tuple[str, ...]]:
    stations = {s.station_id: s for s in line_stations(conn, line_id)}
    for station_id in (from_id, to_id):
        if station_id not in stations:
            raise Refused(404, "unknown_station", "That station is not on this line.")
    if from_id == to_id:
        raise Refused(422, "same_station", "Pick two different stations.")
    for station_id in (from_id, to_id):
        if stations[station_id].is_terminus:
            raise Refused(
                422,
                "end_of_line",
                f"{stations[station_id].name} is an end of the line. Trips that start or "
                "end at one are not covered yet, because the boards there do not show "
                "reliable times.",
            )
    directions = trip_directions(conn, line_id, from_id, to_id)
    if not directions:
        raise Refused(422, "no_direct_train", "No train runs directly between these two stations.")
    return stations[from_id], stations[to_id], directions


def special_timetable(moment: datetime) -> bool:
    """Whether the moment falls on a Christmas or New Year service day (05:00 to 05:00)."""
    service_day = (london(moment) - SERVICE_DAY_STARTS).date()
    return (service_day.month, service_day.day) in SPECIAL_DAYS


def check_time(asked_at: datetime, now: datetime) -> None:
    if asked_at > now:
        raise Refused(422, "future", "That time has not come yet.")
    if asked_at < now - ASK_BACK:
        raise Refused(422, "too_old", "Ask about a time in the last 28 days.")


def loaded_days(conn: Conn, line_id: str) -> dict[date, tuple[str, bool]]:
    rows = conn.execute(
        "select london_date, day_kind, is_strike from load_run where line_id = %s", (line_id,)
    ).fetchall()
    return {r[0]: (str(r[1]), bool(r[2])) for r in rows}


def service_hours(conn: Conn, line_id: str) -> dict[str, tuple[int, int]]:
    rows = conn.execute(
        "select day_type, start_minute, end_minute from service_hours where line_id = %s",
        (line_id,),
    ).fetchall()
    return {str(r[0]): (int(r[1]), int(r[2])) for r in rows}


Sightings = dict[tuple[str, str], list[tuple[datetime, str]]]


def sightings(
    conn: Conn,
    line_id: str,
    directions: Sequence[str],
    stations: Sequence[str],
    days: Sequence[date],
) -> Sightings:
    """The trains seen at each (direction, station) on those London days, in time order."""
    rows = conn.execute(
        "select direction, station_id, day_start, seconds, vehicles from station_day"
        " where line_id = %s and station_id = any(%s) and direction = any(%s)"
        " and london_date = any(%s)",
        (line_id, list(stations), list(directions), list(days)),
    ).fetchall()
    seen: Sightings = defaultdict(list)
    for direction, station_id, day_start, seconds, vehicles in rows:
        # psycopg gives day_start in the session's time zone, and adding a
        # timedelta to an aware datetime moves its wall clock; in UTC the two
        # agree even on a day the London clocks change.
        start = day_start.astimezone(UTC)
        seen[(str(direction), str(station_id))].extend(
            (start + timedelta(seconds=s), str(v)) for s, v in zip(seconds, vehicles, strict=True)
        )
    for passes in seen.values():
        passes.sort()
    return seen


@dataclass(frozen=True)
class Leg:
    """One direction's trains at the two stations, indexed once for every moment asked."""

    leaving: list[tuple[datetime, str]]
    again: dict[str, list[datetime]] = field(default_factory=dict)
    arriving: dict[str, list[datetime]] = field(default_factory=dict)


def _by_vehicle(passes: Sequence[tuple[datetime, str]]) -> dict[str, list[datetime]]:
    times: dict[str, list[datetime]] = defaultdict(list)
    for moment, vehicle in passes:
        times[vehicle].append(moment)
    return dict(times)


def legs(seen: Sightings, directions: Sequence[str], from_id: str, to_id: str) -> list[Leg]:
    found = []
    for direction in directions:
        leaving = seen.get((direction, from_id), [])
        found.append(
            Leg(leaving, _by_vehicle(leaving), _by_vehicle(seen.get((direction, to_id), [])))
        )
    return found


def first_arrival(asked_at: datetime, trip_legs: Sequence[Leg]) -> datetime | None:
    """The earliest arrival at the second station of a train that leaves the first within
    HORIZON of asked_at.

    A train counts if it reaches the second station within RIDE_LIMIT of leaving.
    If the same vehicle is back at the first station before it arrives, that pass
    began an earlier lap, and its later pass is the candidate.
    """
    best: datetime | None = None
    for leg in trip_legs:
        leaving = leg.leaving
        index = bisect_left(leaving, (asked_at, ""))
        while index < len(leaving) and leaving[index][0] < asked_at + HORIZON:
            left_at, vehicle = leaving[index]
            index += 1
            there = leg.arriving.get(vehicle, [])
            at = bisect_right(there, left_at)
            if at == len(there) or there[at] >= left_at + RIDE_LIMIT:
                continue
            arrived_at = there[at]
            back = leg.again[vehicle]
            later = bisect_right(back, left_at)
            if later < len(back) and back[later] < arrived_at:
                continue
            if best is None or arrived_at < best:
                best = arrived_at
    return best


def earliest_arrivals(
    conn: Conn,
    line_id: str,
    directions: Sequence[str],
    from_id: str,
    to_id: str,
    asked: Sequence[datetime],
) -> dict[datetime, datetime | None]:
    """For each asked moment, the earliest arrival at to_id of a train leaving from_id in time."""
    if not asked:
        return {}
    # Everything a moment needs lies within WINDOW of it, which can run past
    # London midnight into the next day's rows.
    days = sorted(
        {london_date(moment) for moment in asked}
        | {london_date(moment + WINDOW) for moment in asked}
    )
    seen = sightings(conn, line_id, directions, (from_id, to_id), days)
    trip_legs = legs(seen, directions, from_id, to_id)
    return {moment: first_arrival(moment, trip_legs) for moment in asked}


def gap_overlaps(
    conn: Conn, line_id: str, windows: Sequence[tuple[datetime, datetime]]
) -> list[bool]:
    """Whether a collection gap overlaps each [start, end) window."""
    if not windows:
        return []
    rows = conn.execute(
        GAPS_SQL,
        {
            "line_id": line_id,
            "starts": [start for start, _ in windows],
            "ends": [end for _, end in windows],
        },
    ).fetchall()
    return [bool(r[1]) for r in rows]


def _tidy(text: str | None) -> str | None:
    """Collapse runs of whitespace and trim the ends; an empty result is no text."""
    if text is None:
        return None
    return " ".join(text.split()) or None


def tfl_said(
    conn: Conn, line_id: str, start: datetime, end: datetime
) -> tuple[tuple[Said, ...], bool]:
    """TfL's status over [start, end) in time order, and whether part of it was not recorded."""
    rows = conn.execute(
        "select starts_at, ends_at, is_missing, severity_description, reason, is_planned, cause"
        " from status where line_id = %s and starts_at < %s and ends_at > %s"
        " order by starts_at",
        (line_id, end, start),
    ).fetchall()
    said: list[Said] = []
    not_recorded = False
    covered_to = start
    for starts_at, ends_at, is_missing, description, reason, is_planned, cause in rows:
        if starts_at > covered_to:
            not_recorded = True
        covered_to = max(covered_to, ends_at)
        if is_missing:
            not_recorded = True
            continue
        # TfL's text sometimes carries stray spaces. Tidy it before comparing, so runs
        # that differ only in spacing merge, and the page and API quote clean text.
        description = _tidy(description)
        reason = _tidy(reason)
        if said and (said[-1].status, said[-1].reason, said[-1].is_planned) == (
            description,
            reason,
            is_planned,
        ):
            said[-1] = replace(said[-1], ends_at=ends_at)
        else:
            said.append(Said(starts_at, ends_at, description, reason, is_planned, cause))
    if covered_to < end:
        not_recorded = True
    return tuple(said), not_recorded


def decide(
    took: timedelta, compared: Sequence[timedelta]
) -> tuple[Verdict, Reason | None, timedelta | None, int | None]:
    """The verdict from took and the comparison days' times (D81, steps 5 and 6)."""
    if len(compared) < MIN_COMPARED:
        return "not_known", "too_few_days", None, None
    usual = timedelta(seconds=median(t.total_seconds() for t in compared))
    # Rounded down, and the verdict uses the same whole minutes the page shows.
    late = floor((took - usual) / MINUTE)
    return ("late_15" if late >= LATE_MINUTES else "not_late_15"), None, usual, late


def answer(
    conn: Conn,
    line_id: str,
    from_id: str,
    to_id: str,
    asked_at: datetime,
    *,
    now: datetime,
    shown: Collection[str] | None = None,
) -> Answer:
    line = line_info(conn, line_id, shown)
    from_station, to_station, directions = check_trip(conn, line_id, from_id, to_id)
    check_time(asked_at, now)
    days = loaded_days(conn, line_id)
    asked_day = london_date(asked_at)
    kind, strike = days.get(asked_day, (None, False))
    result = Answer(
        line_id=line_id,
        from_station=from_station,
        to_station=to_station,
        asked_at=asked_at,
        verdict="not_known",
        strike_day=strike,
        day_kind=kind,
        data_to=max(days) if days else None,
        data_from=min(days) if days else None,
        line_name=line.label,
    )

    # 1 to 3: whether the data can answer at all.
    if kind is None or london_date(asked_at + WINDOW) not in days:
        return replace(result, reason="not_loaded")
    if special_timetable(asked_at):
        return replace(result, reason="special_timetable")
    if not in_service(asked_at, service_hours(conn, line_id)):
        return replace(result, reason="outside_service_hours")
    arrived_at = earliest_arrivals(conn, line_id, directions, from_id, to_id, [asked_at])[asked_at]
    said, not_recorded = tfl_said(
        conn, line_id, asked_at, arrived_at if arrived_at is not None else asked_at + HORIZON
    )
    result = replace(result, arrived_at=arrived_at, tfl_said=said, status_not_recorded=not_recorded)
    window_end = arrived_at if arrived_at is not None else asked_at + WINDOW
    if gap_overlaps(conn, line_id, [(asked_at, window_end)])[0]:
        return replace(result, reason="collection_gap")

    # 4: no train made the trip.
    if arrived_at is None:
        return replace(result, verdict="no_train")
    took = arrived_at - asked_at

    # 5 and 6: compare with the same clock time on other days of the same kind.
    today = london_date(now)
    first = today - timedelta(days=COMPARE_DAYS)
    clock = clock_time(asked_at)
    starts: list[datetime] = []
    for day in sorted(days):
        day_kind, day_strike = days[day]
        if day == asked_day or day_kind != kind or day_strike or not first <= day < today:
            continue
        start = at_clock_time(day, clock)
        if (
            start is not None
            and not special_timetable(start)
            and london_date(start + WINDOW) in days
        ):
            starts.append(start)
    arrivals = earliest_arrivals(conn, line_id, directions, from_id, to_id, starts)
    windows = [(s, a if (a := arrivals[s]) is not None else s + WINDOW) for s in starts]
    gapped = gap_overlaps(conn, line_id, windows)
    compared = [
        arrival - start
        for start, is_gapped in zip(starts, gapped, strict=True)
        if not is_gapped and (arrival := arrivals[start]) is not None
    ]
    verdict, reason, usual, late = decide(took, compared)
    refund = None
    if verdict == "late_15" and late is not None:
        refund = refund_outlook(
            late_minutes=late,
            refund_minutes=line.refund_minutes,
            line_name=line.label,
            strike_day=strike,
            said=[Disruption(s.status, s.reason, s.cause, s.is_planned) for s in said],
            status_not_recorded=not_recorded,
        )
    return replace(
        result,
        verdict=verdict,
        reason=reason,
        took=took,
        usual=usual,
        compared_days=len(compared),
        late_minutes=late,
        refund=refund,
    )


KIND_PLURAL = {"weekday": "weekdays", "saturday": "Saturdays", "sunday": "Sundays"}


def message(result: Answer) -> str:
    """The answer in plain words, as the page and the API both give it."""
    if result.verdict == "late_15":
        return f"Longer than usual by about {result.late_minutes} minutes."
    if result.verdict == "not_late_15":
        return "Within 15 minutes of usual."
    if result.verdict == "no_train":
        return "We saw no train make this trip in the next 90 minutes."
    if result.reason == "not_loaded":
        if result.data_to is None:
            return "We have not loaded any days yet, so we cannot say."
        if result.data_from is not None and london_date(result.asked_at) < result.data_from:
            return (
                "We have not loaded that day yet for this line, so we cannot say. "
                f"Its data starts on {result.data_from:%-d %B %Y}."
            )
        return (
            f"We have not loaded that day yet, so we cannot say. "
            f"Data runs to {result.data_to:%-d %B %Y}."
        )
    if result.reason == "special_timetable":
        return (
            "TfL runs a special timetable over Christmas and New Year, so there is no "
            "usual time to compare with and we cannot say."
        )
    if result.reason == "outside_service_hours":
        return "The line was not scheduled to run at that time, so we cannot say."
    if result.reason == "collection_gap":
        return "We were not collecting train times for part of that time, so we cannot say."
    kinds = KIND_PLURAL.get(result.day_kind or "", "days")
    return (
        f"We found {result.compared_days} other {kinds} to compare with, and need "
        f"{MIN_COMPARED}, so we cannot say yet."
    )
