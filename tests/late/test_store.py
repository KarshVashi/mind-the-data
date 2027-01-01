"""Writing the store: each write is one transaction, and a reload gives the same rows."""

from datetime import date, datetime, timedelta

import psycopg
import pytest
from psycopg import sql

from mtd_late import seeds, store
from mtd_late.causes import compile_patterns
from mtd_late.londontime import day_bounds
from mtd_late.source import DayData, Pass, RouteStop, Station, StatusInterval
from mtd_pg.cluster import Cluster
from mtd_pg.migrate import connect, create_database

from .helpers import HOURS, LINE, OXC, STD, Conn, at, table_rows

DAY = date(2026, 12, 10)
MINUTE = timedelta(minutes=1)
CENTRAL = store.LineRow("Central", "tube", 15)
PATTERNS = compile_patterns(seeds.cause_patterns())


def polls(day: date, *, hole: tuple[datetime, datetime] | None = None) -> tuple[datetime, ...]:
    """A successful poll each minute from 10 minutes before the day to 10 minutes after it."""
    start, end = day_bounds(day)
    found: list[datetime] = []
    moment = start - 10 * MINUTE
    while moment < end + 10 * MINUTE:
        if hole is None or not hole[0] <= moment < hole[1]:
            found.append(moment)
        moment += MINUTE
    return tuple(found)


def day_data(
    day: date,
    passes: list[Pass] | None = None,
    status: list[StatusInterval] | None = None,
    polled_at: tuple[datetime, ...] | None = None,
) -> DayData:
    return DayData(
        LINE,
        day,
        tuple(passes or ()),
        tuple(status or ()),
        polls(day) if polled_at is None else polled_at,
        0,
    )


def status_run(
    starts_at: datetime,
    ends_at: datetime,
    description: str = "Good Service",
    reason: str | None = None,
) -> StatusInterval:
    return StatusInterval(starts_at, ends_at, False, description, reason, False)


def train(vehicle: str, leaves: datetime) -> list[Pass]:
    return [
        Pass("inbound", STD, vehicle, leaves),
        Pass("inbound", OXC, vehicle, leaves + 20 * MINUTE),
    ]


def load(conn: Conn, data: DayData) -> store.DayCounts:
    return store.load_day(
        conn,
        data,
        day_kind="weekday",
        is_strike=False,
        source_commit="abc123",
        patterns=PATTERNS,
    )


def test_migrating_again_applies_nothing(conn: Conn) -> None:
    assert store.migrate(conn) == []


def test_reference_keeps_only_stations_on_the_routes(conn: Conn) -> None:
    stations = [
        Station(STD, "Stratford", False),
        Station(OXC, "Oxford Circus", False),
        Station("OFF", "Off The Line", False),
    ]
    stops = [
        RouteStop("outbound", 1, 1, OXC),
        RouteStop("outbound", 1, 2, STD),
        RouteStop("inbound", 1, 1, STD),
        RouteStop("inbound", 1, 2, OXC),
    ]
    assert store.replace_reference(conn, LINE, stations, stops, HOURS, CENTRAL) == 2
    # Listed in inbound order.
    assert conn.execute("select station_id, line_order from station order by 2").fetchall() == [
        (STD, 1),
        (OXC, 2),
    ]
    renamed = store.LineRow("Central line", "tube", 15)
    assert (
        store.replace_reference(conn, LINE, stations, stops[2:3], {"sun": (195, 1470)}, renamed)
        == 1
    )
    assert conn.execute("select line_name from line").fetchall() == [("Central line",)]
    assert conn.execute("select station_id from station").fetchall() == [(STD,)]
    assert conn.execute("select count(*) from route_stop").fetchone() == (1,)
    assert conn.execute("select day_type from service_hours").fetchall() == [("sun",)]


def test_loading_a_day_twice_gives_the_same_rows(conn: Conn) -> None:
    passes = [*train("101", at(DAY, "08:30")), *train("102", at(DAY, "08:40"))]
    # Two visits of the inference can give the same pass twice.
    passes.append(passes[0])
    status = [
        status_run(at(DAY, "05:00"), at(DAY, "09:00")),
        StatusInterval(at(DAY, "09:00"), at(DAY, "09:20"), True, None, None, None),
    ]
    data = day_data(DAY, passes, status, polls(DAY, hole=(at(DAY, "12:00"), at(DAY, "12:05"))))
    first = load(conn, data)
    once = table_rows(conn)
    second = load(conn, data)
    assert first == second == store.DayCounts(passes=4, status_intervals=2, poll_gaps=1)
    assert table_rows(conn) == once


def test_a_load_that_fails_half_way_changes_nothing(conn: Conn) -> None:
    load(
        conn,
        day_data(
            DAY, train("101", at(DAY, "08:30")), [status_run(at(DAY, "05:00"), at(DAY, "09:00"))]
        ),
    )
    before = table_rows(conn)
    # The day's rows are deleted first; then the last new pass breaks a check.
    broken = [*train("201", at(DAY, "10:00")), Pass("sideways", STD, "202", at(DAY, "10:10"))]
    with pytest.raises(psycopg.errors.CheckViolation):
        load(conn, day_data(DAY, broken, [status_run(at(DAY, "05:00"), at(DAY, "11:00"))]))
    assert table_rows(conn) == before


def test_a_status_run_across_midnight_is_kept_once_with_its_latest_end(conn: Conn) -> None:
    before = date(2026, 12, 9)
    starts = at(before, "23:00")
    load(conn, day_data(before, status=[status_run(starts, at(DAY, "00:30"), "Minor Delays")]))
    # The next day's read sees the same run, which has since gone on longer.
    load(conn, day_data(DAY, status=[status_run(starts, at(DAY, "02:00"), "Minor Delays")]))
    assert conn.execute("select starts_at, ends_at from status").fetchall() == [
        (starts, at(DAY, "02:00"))
    ]


def test_a_day_without_polls_is_one_long_gap(conn: Conn) -> None:
    assert load(conn, day_data(DAY, polled_at=())).poll_gaps == 1
    assert conn.execute("select starts_at, ends_at from poll_gap").fetchall() == [day_bounds(DAY)]


def test_old_days_are_dropped(conn: Conn) -> None:
    old = date(2026, 12, 1)
    for day in (old, DAY):
        load(
            conn,
            day_data(
                day,
                train(f"{day:%d}", at(day, "08:30")),
                [status_run(at(day, "05:00"), at(day, "23:00"))],
                polls(day, hole=(at(day, "12:00"), at(day, "12:05"))),
            ),
        )
    assert store.drop_before(conn, LINE, date(2026, 12, 5)) == 1
    assert store.loaded_days(conn, LINE) == {DAY}
    for table in ("station_day", "poll_gap"):
        query = sql.SQL("select distinct london_date from {}").format(sql.Identifier(table))
        assert conn.execute(query).fetchall() == [(DAY,)]
    assert conn.execute("select starts_at from status").fetchall() == [(at(DAY, "05:00"),)]


def test_the_calendar_is_marked_again(conn: Conn) -> None:
    load(conn, day_data(DAY))
    store.refresh_calendar(conn, LINE, {DAY: "sunday"}, frozenset({DAY}))
    assert conn.execute("select day_kind, is_strike from load_run").fetchone() == ("sunday", True)


def test_the_reader_can_read_and_do_nothing_else(pg_cluster: Cluster) -> None:
    name = "late_grant_test"
    create_database(pg_cluster.conninfo("postgres"), name)
    with connect(pg_cluster.conninfo(name), autocommit=True) as owner:
        store.migrate(owner)
        owner.execute("create role late_reader login")
        store.grant_reader(owner, "late_reader")
        # A table a later migration adds is readable without a new grant.
        owner.execute("create table later (id integer)")
    tables = (
        "line",
        "station",
        "route_stop",
        "service_hours",
        "station_day",
        "status",
        "poll_gap",
        "load_run",
    )
    with connect(pg_cluster.conninfo(name, user="late_reader"), autocommit=True) as reader:
        for table in (*tables, "later"):
            query = sql.SQL("select count(*) from {}").format(sql.Identifier(table))
            assert reader.execute(query).fetchone() == (0,)
        for statement in (
            "insert into later values (1)",
            "update load_run set passes = 0",
            "delete from station_day",
            "truncate status",
            "create table mine (id integer)",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                reader.execute(statement)


@pytest.mark.parametrize(
    "attributes",
    ["createrole", "createdb", "bypassrls", "superuser"],
)
def test_a_reader_that_can_do_more_is_refused(conn: Conn, attributes: str) -> None:
    role = f"late_too_much_{attributes}"
    conn.execute(sql.SQL("create role {} login " + attributes).format(sql.Identifier(role)))
    with pytest.raises(ValueError, match="can do more than read"):
        store.grant_reader(conn, role)


def test_a_reader_that_can_write_through_a_role_is_refused(conn: Conn) -> None:
    # As on Neon, where console roles hold neon_superuser and so pg_write_all_data.
    conn.execute("create role late_writes_all login in role pg_write_all_data")
    with pytest.raises(ValueError, match="can do more than read"):
        store.grant_reader(conn, "late_writes_all")


def test_a_reader_must_exist(conn: Conn) -> None:
    with pytest.raises(ValueError, match="no role named"):
        store.grant_reader(conn, "late_nobody")


def test_a_day_is_one_row_per_station_and_direction_in_time_order(conn: Conn) -> None:
    passes = [*train("102", at(DAY, "08:40")), *train("101", at(DAY, "08:30"))]
    passes.append(Pass("outbound", STD, "301", at(DAY, "09:00")))
    load(conn, day_data(DAY, passes))
    start, _ = day_bounds(DAY)
    rows = conn.execute(
        "select direction, station_id, day_start, seconds, vehicles from station_day"
        " order by direction, station_id"
    ).fetchall()
    eight_thirty = 8 * 3600 + 30 * 60
    assert rows == [
        ("inbound", OXC, start, [eight_thirty + 1200, eight_thirty + 1800], ["101", "102"]),
        ("inbound", STD, start, [eight_thirty, eight_thirty + 600], ["101", "102"]),
        ("outbound", STD, start, [9 * 3600], ["301"]),
    ]


def test_seconds_count_from_the_london_midnight_in_summer_too() -> None:
    summer = date(2026, 7, 1)
    start, _ = day_bounds(summer)
    rows = store.station_days([("inbound", STD, at(summer, "00:05"), "1")], start)
    assert rows == [("inbound", STD, [300], ["1"])]


def test_the_cause_is_stored_with_each_status_run(conn: Conn) -> None:
    status = [
        status_run(at(DAY, "05:00"), at(DAY, "08:00")),
        status_run(
            at(DAY, "08:00"),
            at(DAY, "09:00"),
            "Severe Delays",
            "Central Line: Severe delays while we fix a signal failure at Queensway.",
        ),
        status_run(at(DAY, "09:00"), at(DAY, "10:00"), "Minor Delays", "Minor delays."),
    ]
    load(conn, day_data(DAY, status=status))
    assert conn.execute("select cause from status order by starts_at").fetchall() == [
        (None,),
        ("Signal failures",),
        ("No cause given",),
    ]


def test_causes_are_worked_out_again_after_a_seed_edit(conn: Conn) -> None:
    leaves = "Piccadilly Line: No service between Rayners Lane and Uxbridge due to leaf fall."
    status = [
        status_run(at(DAY, "05:00"), at(DAY, "08:00")),
        status_run(at(DAY, "08:00"), at(DAY, "09:00"), "Part Suspended", leaves),
        status_run(at(DAY, "09:00"), at(DAY, "10:00"), "Part Suspended", leaves),
    ]
    load(conn, day_data(DAY, status=status))
    assert conn.execute(
        "select count(*) from status where cause = 'No cause given'"
    ).fetchone() == (2,)
    weather = compile_patterns(
        [
            *seeds.cause_patterns(),
            {"cause": "Flooding and weather", "pattern": "leaf fall", "priority": "1"},
        ]
    )
    assert store.refresh_causes(conn, LINE, weather) == 2
    assert conn.execute("select cause from status order by starts_at").fetchall() == [
        (None,),
        ("Flooding and weather",),
        ("Flooding and weather",),
    ]
    # Nothing left to change: a second refresh touches no rows.
    assert store.refresh_causes(conn, LINE, weather) == 0


def test_the_old_per_train_table_is_gone(conn: Conn) -> None:
    assert conn.execute("select to_regclass('public.pass')").fetchone() == (None,)


def test_the_migration_to_station_days_runs_over_a_loaded_store(
    pg_cluster: Cluster, tmp_path_factory: pytest.TempPathFactory
) -> None:
    # As the live store meets it: 0001 applied with a day loaded, then the load's own
    # migrate step applies 0002. Every day is to be loaded again; status runs stay.
    from mtd_pg import migrate as pg_migrate

    name = "late_migration_test"
    create_database(pg_cluster.conninfo("postgres"), name)
    first_only = tmp_path_factory.mktemp("migrations")
    (first_only / "0001_schema.sql").write_text((store.MIGRATIONS / "0001_schema.sql").read_text())
    with connect(pg_cluster.conninfo(name), autocommit=True) as conn:
        assert pg_migrate.migrate(conn, first_only, lock_id=store.MIGRATION_LOCK) == ["0001_schema"]
        conn.execute(
            "insert into pass values ('central', 'inbound', 'STD', '2026-12-10 08:30Z', '101',"
            " '2026-12-10')"
        )
        conn.execute(
            "insert into status (line_id, starts_at, ends_at, is_missing, severity_description,"
            " reason, is_planned) values ('central', '2026-12-10 05:00Z', '2026-12-10 09:00Z',"
            " false, 'Good Service', null, false)"
        )
        conn.execute(
            "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
            " status_intervals, poll_gaps, source_commit)"
            " values ('central', '2026-12-10', 'weekday', false, 1, 1, 0, 'old')"
        )
        assert store.migrate(conn) == ["0002_every_line"]
        assert conn.execute("select to_regclass('public.pass')").fetchone() == (None,)
        assert conn.execute("select count(*) from load_run").fetchone() == (0,)
        assert conn.execute("select count(*), count(cause) from status").fetchone() == (1, 0)
        assert store.loaded_days(conn, LINE) == set()
