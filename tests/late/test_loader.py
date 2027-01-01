"""The daily load: which days it reads, and that one bad day or line does not stop the rest."""

import json
import re
import threading
from datetime import date

import pytest

from mtd_late import loader, seeds, store

from .helpers import LINE, NAMES, ROUTES, TERMINI, Conn, FakeResult

TODAY = date(2026, 12, 25)
PASS_COLUMNS = ["direction", "naptan_id", "vehicle_id", "pass_time"]
STATUS_COLUMNS = [
    "interval_start_utc",
    "interval_end_utc",
    "is_missing",
    "status_severity_description",
    "reason",
    "is_planned",
]


class LineAthena:
    """Answers the loader's queries for the made-up line: one train a day, and one bad day."""

    def __init__(self, *, bad_day: date | None = None) -> None:
        self.bad_day = bad_day
        self.days_read: list[date] = []

    def __call__(self, sql: str) -> FakeResult:
        if "from dim_line_station_role" in sql:
            return FakeResult(
                ["naptan_id", "station_name", "is_terminus"],
                [[s, NAMES[s], str(s in TERMINI).lower()] for s in NAMES],
            )
        if "from stg_route_sequence" in sql:
            if f"line_id = '{LINE}'" not in sql:
                return FakeResult(["direction", "route_ordinal", "stop_sequence", "naptan_id"], [])
            return FakeResult(
                ["direction", "route_ordinal", "stop_sequence", "naptan_id"],
                [
                    [direction, str(ordinal), str(position), station]
                    for (direction, ordinal), stops in ROUTES.items()
                    for position, station in enumerate(stops, start=1)
                ],
            )
        if "from int_station_vehicle_passes" in sql:
            found = re.search(r"london_date = date '([0-9-]+)'", sql)
            assert found is not None
            day = date.fromisoformat(found.group(1))
            self.days_read.append(day)
            if day == self.bad_day:
                raise RuntimeError("the query failed")
            return FakeResult(
                PASS_COLUMNS,
                [
                    ["inbound", "STD", f"{day:%d}", f"{day} 08:30:00.000000"],
                    ["inbound", "OXC", f"{day:%d}", f"{day} 08:50:00.000000"],
                ],
            )
        if "from int_status_intervals" in sql:
            return FakeResult(STATUS_COLUMNS, [])
        if "from stg_line_arrival_polls" in sql:
            return FakeResult(["polled_at"], [])
        raise AssertionError(f"unexpected query: {sql}")


def test_the_newest_days_are_always_read_again() -> None:
    loaded = {date(2026, 12, d) for d in range(17, 25)}
    assert loader.plan_days(TODAY, 7, loaded) == [
        date(2026, 12, 24),
        date(2026, 12, 23),
        date(2026, 12, 22),
    ]


def test_older_days_are_read_only_when_missing() -> None:
    assert loader.plan_days(TODAY, 6, {date(2026, 12, 20)}) == [
        date(2026, 12, 24),
        date(2026, 12, 23),
        date(2026, 12, 22),
        date(2026, 12, 21),
        date(2026, 12, 19),
    ]


def test_reload_reads_every_day() -> None:
    loaded = {date(2026, 12, d) for d in range(17, 25)}
    assert len(loader.plan_days(TODAY, 7, loaded, reload=True)) == 7


def test_no_day_before_the_first_is_read() -> None:
    assert loader.plan_days(date(2026, 11, 20), 56, set()) == [
        date(2026, 11, 19),
        date(2026, 11, 18),
        date(2026, 11, 17),
    ]


def test_a_bad_day_is_counted_and_the_others_still_load(
    conn: Conn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(seeds, "strike_days", lambda _: frozenset({date(2026, 12, 23)}))
    athena = LineAthena(bad_day=date(2026, 12, 22))
    with caplog.at_level("INFO", logger="mtd_late.loader"):
        failures = loader.run(
            conn, athena, [LINE], today=TODAY, days=5, reload=False, source_commit="abc123"
        )
    assert failures == 1
    assert store.loaded_days(conn, LINE) == {
        date(2026, 12, 24),
        date(2026, 12, 23),
        date(2026, 12, 21),
        date(2026, 12, 20),
    }
    calendar = {
        row[0]: (row[1], row[2])
        for row in conn.execute("select london_date, day_kind, is_strike from load_run")
    }
    assert calendar[date(2026, 12, 20)] == ("sunday", False)
    assert calendar[date(2026, 12, 23)] == ("weekday", True)
    assert conn.execute("select count(*) from station where is_terminus").fetchone() == (3,)

    events = [json.loads(r.message) for r in caplog.records if r.message.startswith("{")]
    days = [e for e in events if e["event"] == "late_load_day"]
    assert [e["passes"] for e in days] == [2, 2, 2, 2]
    failed = [e for e in events if e["event"] == "late_load_failed"]
    assert failed == [
        {
            "event": "late_load_failed",
            "line": LINE,
            "london_date": "2026-12-22",
            "error": "RuntimeError",
            "sqlstate": None,
        }
    ]
    # Every line the load logs is one JSON object, with no error text or traceback.
    assert all(r.message.startswith("{") for r in caplog.records)
    assert "the query failed" not in caplog.text

    # The next run reads the newest three again and the missing day, not the rest.
    athena.days_read.clear()
    athena.bad_day = None
    loader.run(conn, athena, [LINE], today=TODAY, days=5, reload=False, source_commit="abc123")
    # Days are read side by side, so the order they are asked for is not fixed.
    assert sorted(athena.days_read) == [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)]


def test_a_line_that_fails_does_not_stop_the_next(conn: Conn) -> None:
    athena = LineAthena()
    failures = loader.run(
        conn, athena, ["northern", LINE], today=TODAY, days=1, reload=False, source_commit="x"
    )
    assert failures == 1
    assert store.loaded_days(conn, LINE) == {date(2026, 12, 24)}


def test_days_past_the_keep_window_are_dropped(conn: Conn) -> None:
    athena = LineAthena()
    loader.run(conn, athena, [LINE], today=TODAY, days=1, reload=False, source_commit="x")
    later = date(2027, 2, 20)
    loader.run(conn, athena, [LINE], today=later, days=1, reload=False, source_commit="x")
    assert store.loaded_days(conn, LINE) == {date(2027, 2, 19)}


def test_days_read_side_by_side_come_back_in_plan_order() -> None:
    seen_threads: set[int] = set()
    gate = threading.Barrier(3, timeout=5)
    columns = {
        "int_station_vehicle_passes": PASS_COLUMNS,
        "int_status_intervals": STATUS_COLUMNS,
        "stg_line_arrival_polls": ["polled_at"],
    }

    def query(sql: str) -> FakeResult:
        seen_threads.add(threading.get_ident())
        if "int_station_vehicle_passes" in sql:
            # Three days must be in flight at once to pass the barrier.
            gate.wait()
            if "2026-12-02" in sql:
                raise RuntimeError("bad day")
        table = next(name for name in columns if name in sql)
        return FakeResult(columns[table], [])

    days = [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]
    results = list(loader.read_days(query, LINE, days, readers=3))
    assert [day for day, _, _ in results] == days
    assert isinstance(results[1][1], RuntimeError)
    assert not isinstance(results[0][1], Exception)
    assert not isinstance(results[2][1], Exception)
    assert len(seen_threads) == 3
