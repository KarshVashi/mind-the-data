"""Write the late-trip checker's store: migrations, reference data and one day at a time.

Every write is one transaction, so a load that fails half way changes
nothing, and loading a day twice gives the same rows.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow

from mtd_late.causes import Pattern, cause_of
from mtd_late.gaps import collection_gaps
from mtd_late.londontime import day_bounds
from mtd_late.lookup import COMPARE_DAYS
from mtd_late.source import DayData, RouteStop, Station
from mtd_pg import migrate as pg_migrate

Conn = psycopg.Connection[TupleRow]
MIGRATIONS = Path(__file__).parent / "migrations"
# Any fixed number; only callers of this database share it.
MIGRATION_LOCK = 22_081
# D81 compares with the 56 London days before today, so they are all kept.
KEEP_DAYS = COMPARE_DAYS
# Write access through a privilege, predefined role (such as Neon's
# neon_superuser, which holds pg_write_all_data) or role attribute.
MORE_THAN_READ_SQL = """
select
    has_table_privilege(roles.rolname, 'load_run', 'insert')
    or has_table_privilege(roles.rolname, 'load_run', 'update')
    or has_table_privilege(roles.rolname, 'load_run', 'delete')
    or roles.rolsuper
    or roles.rolcreaterole
    or roles.rolcreatedb
    or roles.rolbypassrls
from pg_roles as roles
where roles.rolname = coalesce(%s::name, current_user)
"""


@dataclass(frozen=True)
class LineRow:
    """The line's row: its name and mode from lines.csv, and TfL's refund threshold."""

    line_name: str
    mode_name: str
    refund_minutes: int | None


@dataclass(frozen=True)
class DayCounts:
    """What one day's load wrote, for its log line and load_run row.

    status_intervals counts every status run that overlaps the day, so a run
    across midnight counts on both days and a covered day never shows 0.
    """

    passes: int
    status_intervals: int
    poll_gaps: int


def migrate(conn: Conn) -> list[str]:
    return pg_migrate.migrate(conn, MIGRATIONS, lock_id=MIGRATION_LOCK)


def can_do_more_than_read(conn: Conn, role: str | None = None) -> bool | None:
    """Whether a role (by default this connection's) can write the store or manage roles.

    None when there is no such role.
    """
    row = conn.execute(MORE_THAN_READ_SQL, (role,)).fetchone()
    return None if row is None else bool(row[0])


def grant_reader(conn: Conn, role: str) -> None:
    """Let the web service's user read every table, now and after later migrations.

    Run as the writing user, which owns the tables, so the default privileges
    cover the tables its later migrations create. Refuses a role that could
    already do more than read: on Neon, every role made in the console or
    API is an administrator, so the reader must be made with SQL.
    """
    more = can_do_more_than_read(conn, role)
    if more is None:
        raise ValueError(f"there is no role named {role}")
    if more:
        raise ValueError(
            f"{role} can do more than read the store; create it with SQL, not in the "
            "Neon console (docs/runbook.md, Late-trip checker)"
        )
    reader = sql.Identifier(role)
    with conn.transaction():
        conn.execute(sql.SQL("grant usage on schema public to {}").format(reader))
        conn.execute(sql.SQL("grant select on all tables in schema public to {}").format(reader))
        conn.execute(
            sql.SQL(
                "alter default privileges in schema public grant select on tables to {}"
            ).format(reader)
        )


def line_order(stops: Iterable[RouteStop]) -> dict[str, int]:
    """Each station's place in a list of the line: first appearance along its routes in order."""
    order: dict[str, int] = {}
    ranked = sorted(
        stops, key=lambda s: (s.direction != "inbound", s.route_ordinal, s.stop_sequence)
    )
    for stop in ranked:
        order.setdefault(stop.station_id, len(order) + 1)
    return order


def replace_reference(
    conn: Conn,
    line_id: str,
    stations: Sequence[Station],
    stops: Sequence[RouteStop],
    hours: Mapping[str, tuple[int, int]],
    line: LineRow,
) -> int:
    """Replace a line's row, stations, routes and service hours. Returns the stations kept.

    Only stations on the latest routes are kept: one off them has no
    direction to travel in.
    """
    order = line_order(stops)
    kept = [s for s in stations if s.station_id in order]
    with conn.transaction():
        conn.execute(
            "insert into line (line_id, line_name, mode_name, refund_minutes)"
            " values (%s, %s, %s, %s) on conflict (line_id) do update set"
            " line_name = excluded.line_name, mode_name = excluded.mode_name,"
            " refund_minutes = excluded.refund_minutes",
            (line_id, line.line_name, line.mode_name, line.refund_minutes),
        )
        for table in ("station", "route_stop", "service_hours"):
            conn.execute(
                sql.SQL("delete from {} where line_id = %s").format(sql.Identifier(table)),
                (line_id,),
            )
        with conn.cursor() as cur:
            cur.executemany(
                "insert into station (line_id, station_id, station_name, is_terminus, line_order)"
                " values (%s, %s, %s, %s, %s)",
                [
                    (line_id, s.station_id, s.station_name, s.is_terminus, order[s.station_id])
                    for s in kept
                ],
            )
            cur.executemany(
                "insert into route_stop"
                " (line_id, direction, route_ordinal, stop_sequence, station_id)"
                " values (%s, %s, %s, %s, %s)",
                [
                    (line_id, s.direction, s.route_ordinal, s.stop_sequence, s.station_id)
                    for s in stops
                ],
            )
            cur.executemany(
                "insert into service_hours (line_id, day_type, start_minute, end_minute)"
                " values (%s, %s, %s, %s)",
                [(line_id, day_type, start, end) for day_type, (start, end) in hours.items()],
            )
    return len(kept)


def station_days(
    passes: Iterable[tuple[str, str, datetime, str]], day_start: datetime
) -> list[tuple[str, str, list[int], list[str]]]:
    """Passes (direction, station, time, vehicle) as one row per station and direction.

    The seconds after day_start and the vehicles are in step, ordered by time
    and then vehicle. Times keep whole seconds, as the boards give them.
    """
    grouped: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
    for direction, station_id, pass_time, vehicle_id in passes:
        seconds = int((pass_time - day_start).total_seconds())
        grouped[(direction, station_id)].append((seconds, vehicle_id))
    found = []
    for (direction, station_id), rows in sorted(grouped.items()):
        ordered = sorted(rows)
        found.append((direction, station_id, [s for s, _ in ordered], [v for _, v in ordered]))
    return found


def load_day(
    conn: Conn,
    data: DayData,
    *,
    day_kind: str,
    is_strike: bool,
    source_commit: str,
    patterns: Sequence[Pattern],
) -> DayCounts:
    """Replace one line's London day: its trains at stations, gaps, status and load_run row."""
    start, end = day_bounds(data.london_date)
    gaps = collection_gaps(data.polled_at, start, end)
    # The same train at the same station and moment can come from two visits
    # of the inference; one is enough for the lookup.
    passes = {(p.direction, p.station_id, p.pass_time, p.vehicle_id) for p in data.passes}
    rows = station_days(passes, start)
    key = (data.line_id, data.london_date)
    with conn.transaction():
        conn.execute("delete from station_day where line_id = %s and london_date = %s", key)
        conn.execute("delete from poll_gap where line_id = %s and london_date = %s", key)
        conn.execute(
            "delete from status where line_id = %s and starts_at >= %s and starts_at < %s",
            (data.line_id, start, end),
        )
        with conn.cursor() as cur:
            cur.executemany(
                "insert into station_day (line_id, direction, station_id, london_date,"
                " day_start, seconds, vehicles) values (%s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        data.line_id,
                        direction,
                        station_id,
                        data.london_date,
                        start,
                        seconds,
                        vehicles,
                    )
                    for direction, station_id, seconds, vehicles in rows
                ],
            )
            cur.executemany(
                "insert into poll_gap (line_id, starts_at, ends_at, london_date)"
                " values (%s, %s, %s, %s)",
                [(data.line_id, g.starts_at, g.ends_at, data.london_date) for g in gaps],
            )
            # A run that began on an earlier day belongs to that day's rows,
            # but its end may have moved since, so it is updated here too.
            cur.executemany(
                "insert into status (line_id, starts_at, ends_at, is_missing,"
                " severity_description, reason, is_planned, cause)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s)"
                " on conflict (line_id, starts_at) do update set"
                " ends_at = excluded.ends_at, is_missing = excluded.is_missing,"
                " severity_description = excluded.severity_description,"
                " reason = excluded.reason, is_planned = excluded.is_planned,"
                " cause = excluded.cause",
                [
                    (
                        data.line_id,
                        s.starts_at,
                        s.ends_at,
                        s.is_missing,
                        s.severity_description,
                        s.reason,
                        s.is_planned,
                        None if s.reason is None else cause_of(s.reason, patterns),
                    )
                    for s in data.status
                ],
            )
        conn.execute(
            "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
            " status_intervals, poll_gaps, loaded_at, source_commit)"
            " values (%s, %s, %s, %s, %s, %s, %s, now(), %s)"
            " on conflict (line_id, london_date) do update set"
            " day_kind = excluded.day_kind, is_strike = excluded.is_strike,"
            " passes = excluded.passes, status_intervals = excluded.status_intervals,"
            " poll_gaps = excluded.poll_gaps, loaded_at = excluded.loaded_at,"
            " source_commit = excluded.source_commit",
            (
                data.line_id,
                data.london_date,
                day_kind,
                is_strike,
                len(passes),
                len(data.status),
                len(gaps),
                source_commit,
            ),
        )
    return DayCounts(len(passes), len(data.status), len(gaps))


def loaded_days(conn: Conn, line_id: str) -> set[date]:
    rows = conn.execute("select london_date from load_run where line_id = %s", (line_id,))
    return {row[0] for row in rows}


def refresh_calendar(
    conn: Conn, line_id: str, kinds: Mapping[date, str], strikes: frozenset[date]
) -> None:
    """Re-mark every loaded day's kind and strike flag, so a seed edit reaches old days."""
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "update load_run set day_kind = %s, is_strike = %s"
            " where line_id = %s and london_date = %s",
            [(kind, day in strikes, line_id, day) for day, kind in kinds.items()],
        )


def refresh_causes(conn: Conn, line_id: str, patterns: Sequence[Pattern]) -> int:
    """Work out the cause of every stored reason again, so a seed edit reaches old days.

    Returns the status rows whose cause changed. A line holds a few hundred
    distinct reasons, so this is cheap next to loading a day.
    """
    reasons = [
        row[0]
        for row in conn.execute(
            "select distinct reason from status where line_id = %s and reason is not null",
            (line_id,),
        )
    ]
    changed = 0
    with conn.transaction(), conn.cursor() as cur:
        for reason in reasons:
            cur.execute(
                "update status set cause = %s"
                " where line_id = %s and reason = %s and cause is distinct from %s",
                (cause := cause_of(reason, patterns), line_id, reason, cause),
            )
            changed += cur.rowcount
    return changed


def drop_before(conn: Conn, line_id: str, keep_from: date) -> int:
    """Delete the line's days before keep_from. Returns the days dropped."""
    start, _ = day_bounds(keep_from)
    with conn.transaction():
        dropped = conn.execute(
            "delete from load_run where line_id = %s and london_date < %s", (line_id, keep_from)
        ).rowcount
        conn.execute(
            "delete from station_day where line_id = %s and london_date < %s",
            (line_id, keep_from),
        )
        conn.execute(
            "delete from poll_gap where line_id = %s and london_date < %s", (line_id, keep_from)
        )
        conn.execute("delete from status where line_id = %s and ends_at <= %s", (line_id, start))
    return dropped
