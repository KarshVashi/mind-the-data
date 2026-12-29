"""Builders for the late-trip checker's tests: a made-up line, its trains and its days.

The line is shaped like the Central: a trunk from EPP to WRP and a branch
that leaves it at LST for BRE. EPP, WRP and BRE are ends of the line.
Inbound runs from EPP westwards.
"""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

import psycopg
from psycopg.rows import TupleRow

from mtd_late.londontime import LONDON, bank_holidays, day_bounds, day_kind

# Words that would tell someone a refund is owed. Only TfL decides.
OWED = re.compile(
    r"\b(owed|entitled|eligible|guaranteed|you will get|you'll get|you can claim|claim your)\b",
    re.IGNORECASE,
)

Conn = psycopg.Connection[TupleRow]
LINE = "central"
EPP, STD, LST, BNK, OXC, WRP, BRA, BRE = "EPP", "STD", "LST", "BNK", "OXC", "WRP", "BRA", "BRE"
NAMES = {
    EPP: "Epping",
    STD: "Stratford",
    LST: "Liverpool Street",
    BNK: "Bank",
    OXC: "Oxford Circus",
    WRP: "West Ruislip",
    BRA: "Branch Halt",
    BRE: "Branch End",
}
TERMINI = frozenset({EPP, WRP, BRE})
ROUTES = {
    ("inbound", 1): (EPP, STD, LST, BNK, OXC, WRP),
    ("inbound", 2): (EPP, STD, LST, BRA, BRE),
    ("outbound", 1): (WRP, OXC, BNK, LST, STD, EPP),
    ("outbound", 2): (BRE, BRA, LST, STD, EPP),
}
# The Central line's rows of transform/seeds/line_operating_hours.csv.
HOURS = {"mon_thu": (310, 1525), "fri": (310, 1660), "sat": (195, 1660), "sun": (195, 1470)}
# When the tests "are": Friday 25 December 2026, 12:00 London (GMT).
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
# The weekdays of 1 to 18 December 2026.
DECEMBER_WEEKDAYS = tuple(
    date(2026, 12, d) for d in range(1, 19) if date(2026, 12, d).isoweekday() <= 5
)


def at(day: date, clock: str) -> datetime:
    """A London wall-clock time on a day, as a UTC moment (the time must happen once)."""
    hours, minutes = (int(part) for part in clock.split(":"))
    moment = datetime.combine(day, time(hours, minutes), tzinfo=LONDON).astimezone(UTC)
    return moment


def seed_line(conn: Conn, *, name: str = "Central", refund_minutes: int | None = 15) -> None:
    conn.execute(
        "insert into line (line_id, line_name, mode_name, refund_minutes)"
        " values (%s, %s, 'tube', %s)",
        (LINE, name, refund_minutes),
    )
    order: dict[str, int] = {}
    for (_, _), stops in sorted(ROUTES.items()):
        for station in stops:
            order.setdefault(station, len(order) + 1)
    with conn.cursor() as cur:
        cur.executemany(
            "insert into station (line_id, station_id, station_name, is_terminus, line_order)"
            " values (%s, %s, %s, %s, %s)",
            [(LINE, s, NAMES[s], s in TERMINI, n) for s, n in order.items()],
        )
        cur.executemany(
            "insert into route_stop (line_id, direction, route_ordinal, stop_sequence, station_id)"
            " values (%s, %s, %s, %s, %s)",
            [
                (LINE, direction, ordinal, position, station)
                for (direction, ordinal), stops in ROUTES.items()
                for position, station in enumerate(stops, start=1)
            ],
        )
        cur.executemany(
            "insert into service_hours (line_id, day_type, start_minute, end_minute)"
            " values (%s, %s, %s, %s)",
            [(LINE, day_type, start, end) for day_type, (start, end) in HOURS.items()],
        )


def add_passes(
    conn: Conn, vehicle: str, direction: str, stops: Sequence[tuple[str, datetime]]
) -> None:
    """Append each pass to its station's London day row, as the load would have written it."""
    with conn.cursor() as cur:
        for station, moment in stops:
            day = moment.astimezone(LONDON).date()
            start, _ = day_bounds(day)
            seconds = int((moment - start).total_seconds())
            cur.execute(
                "insert into station_day (line_id, direction, station_id, london_date, day_start,"
                " seconds, vehicles) values (%s, %s, %s, %s, %s, array[%s], array[%s])"
                " on conflict (line_id, station_id, direction, london_date) do update set"
                " seconds = station_day.seconds || excluded.seconds,"
                " vehicles = station_day.vehicles || excluded.vehicles",
                (LINE, direction, station, day, start, seconds, vehicle),
            )


def add_train(conn: Conn, vehicle: str, leaves: datetime, run: timedelta) -> None:
    """An inbound train from STD to OXC, passing LST and BNK on the way."""
    add_passes(
        conn,
        vehicle,
        "inbound",
        [
            (STD, leaves),
            (LST, leaves + run / 4),
            (BNK, leaves + run / 2),
            (OXC, leaves + run),
        ],
    )


def twenty_minutes(_: time) -> timedelta:
    return timedelta(minutes=20)


def regular_day(
    conn: Conn,
    day: date,
    *,
    run: Callable[[time], timedelta] = twenty_minutes,
    every: int = 10,
    first: str = "05:30",
    last: str = "23:30",
    skip: Callable[[time], bool] = lambda _: False,
) -> None:
    """Trains leave STD every `every` minutes by London clock, each taking run(clock) to OXC."""
    clock = datetime.combine(day, time.fromisoformat(first))
    end = datetime.combine(day, time.fromisoformat(last))
    number = 0
    while clock <= end:
        number += 1
        if not skip(clock.time()):
            leaves = clock.replace(tzinfo=LONDON).astimezone(UTC)
            add_train(conn, f"{day:%m%d}-{number}", leaves, run(clock.time()))
        clock += timedelta(minutes=every)


def mark_loaded(
    conn: Conn, day: date, *, kind: str | None = None, strike: bool = False, passes: int = 0
) -> None:
    conn.execute(
        "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
        " status_intervals, poll_gaps, source_commit) values (%s, %s, %s, %s, %s, 0, 0, 'test')",
        (LINE, day, kind or day_kind(day, bank_holidays()), strike, passes),
    )


def mark_days(conn: Conn, days: Iterable[date], *, strike: bool = False) -> None:
    for day in days:
        mark_loaded(conn, day, strike=strike)


def add_gap(conn: Conn, starts_at: datetime, ends_at: datetime) -> None:
    conn.execute(
        "insert into poll_gap (line_id, starts_at, ends_at, london_date) values (%s, %s, %s, %s)",
        (LINE, starts_at, ends_at, starts_at.astimezone(LONDON).date()),
    )


def add_status(
    conn: Conn,
    starts_at: datetime,
    ends_at: datetime,
    description: str | None = "Good Service",
    reason: str | None = None,
    *,
    missing: bool = False,
    planned: bool = False,
    cause: str | None = None,
) -> None:
    conn.execute(
        "insert into status (line_id, starts_at, ends_at, is_missing, severity_description,"
        " reason, is_planned, cause) values (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            LINE,
            starts_at,
            ends_at,
            missing,
            None if missing else description,
            reason,
            planned,
            cause,
        ),
    )


def table_rows(conn: Conn) -> dict[str, list[tuple[object, ...]]]:
    """Every row of the store's data tables, sorted, to compare before and after."""
    snapshot: dict[str, list[tuple[object, ...]]] = {}
    for table in (
        "line",
        "station",
        "route_stop",
        "service_hours",
        "station_day",
        "status",
        "poll_gap",
    ):
        snapshot[table] = sorted(conn.execute(f"select * from {table}").fetchall(), key=repr)
    snapshot["load_run"] = sorted(
        conn.execute(
            "select line_id, london_date, day_kind, is_strike, passes, status_intervals,"
            " poll_gaps, source_commit from load_run"
        ).fetchall(),
        key=repr,
    )
    return snapshot


@dataclass(frozen=True)
class FakeResult:
    columns: list[str]
    rows: list[list[str | None]]
    bytes_scanned: int = 1000


@dataclass
class FakeAthena:
    """Answers the loader's queries from canned rows, keyed by the table each reads."""

    tables: dict[str, FakeResult]
    asked: list[str] = field(default_factory=list)

    def __call__(self, sql: str) -> FakeResult:
        self.asked.append(sql)
        for table, result in self.tables.items():
            if re.search(rf"\bfrom {table}\b", sql):
                return result
        raise AssertionError(f"unexpected query: {sql}")
