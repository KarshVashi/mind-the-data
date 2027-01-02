"""Reading Athena results: SQL bounds, parsing and refusing odd line ids. No AWS is called."""

from datetime import UTC, date, datetime

import pytest

from mtd_late import source

from .helpers import FakeAthena, FakeResult


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-11-18 00:00:12.000000", datetime(2026, 11, 18, 0, 0, 12, tzinfo=UTC)),
        ("2026-11-18 00:00:12.000 UTC", datetime(2026, 11, 18, 0, 0, 12, tzinfo=UTC)),
        ("2026-11-18 00:00:12", datetime(2026, 11, 18, 0, 0, 12, tzinfo=UTC)),
    ],
)
def test_athena_timestamps_are_utc(text: str, expected: datetime) -> None:
    assert source.parse_timestamp(text) == expected


def test_booleans() -> None:
    assert source.parse_bool("true") is True
    assert source.parse_bool("false") is False
    assert source.parse_bool(None) is None
    with pytest.raises(ValueError):
        source.parse_bool("yes")


@pytest.mark.parametrize("line_id", ["central'", "central; drop table x", "Central", ""])
def test_only_plain_line_ids_reach_sql(line_id: str) -> None:
    with pytest.raises(ValueError):
        source.passes_sql(line_id, date(2026, 12, 10))


def test_passes_are_read_one_partition_at_a_time() -> None:
    sql = source.passes_sql("central", date(2026, 12, 10))
    assert "line_id = 'central'" in sql
    assert "london_date = date '2026-12-10'" in sql


def test_polls_cover_the_day_and_its_margins_in_winter() -> None:
    sql = source.polls_sql("central", date(2026, 12, 10))
    assert "request_path = '/Line/central/Arrivals'" in sql
    assert "dt between date '2026-12-09'\n    and date '2026-12-11'" in sql
    assert "polled_at >= timestamp '2026-12-09 23:50:00'" in sql
    assert "polled_at < timestamp '2026-12-11 00:10:00'" in sql


def test_polls_cover_the_day_and_its_margins_in_summer() -> None:
    # 1 July 2026 in London runs from 23:00 UTC on 30 June to 23:00 UTC on 1 July.
    sql = source.polls_sql("central", date(2026, 7, 1))
    assert "polled_at >= timestamp '2026-06-30 22:50:00'" in sql
    assert "polled_at < timestamp '2026-07-01 23:10:00'" in sql
    assert "dt between date '2026-06-30'" in sql


def test_status_is_every_run_overlapping_the_day() -> None:
    sql = source.status_sql("central", date(2026, 7, 1))
    assert "interval_start_utc < timestamp '2026-07-01 23:00:00'" in sql
    assert "interval_end_utc > timestamp '2026-06-30 23:00:00'" in sql


def test_status_runs_are_cut_where_tfls_reason_changes() -> None:
    # Checked against the dev tables: the Central's 7 runs over 12 November came
    # back as 8 pieces covering the same 1,691 minutes, a Minor Delays run cut
    # where TfL changed "a faulty track" to "train cancellations".
    sql = source.status_sql("central", date(2026, 11, 12))
    assert "from int_status_intervals" in sql
    assert "inner join int_line_minute_status as minutes" in sql
    assert "partition by run_start, reason order by minute_utc" in sql
    assert "group by pieces.run_start, pieces.reason, pieces.piece" in sql
    # Pieces of a run outside the day are left to the days they fall on.
    assert "min(pieces.minute_utc) < timestamp '2026-11-13 00:00:00'" in sql


def test_read_day_parses_each_table() -> None:
    athena = FakeAthena(
        {
            "int_station_vehicle_passes": FakeResult(
                ["direction", "naptan_id", "vehicle_id", "pass_time"],
                [["inbound", "STD", "101", "2026-12-10 08:30:00.000000"]],
            ),
            "int_status_intervals": FakeResult(
                [
                    "interval_start_utc",
                    "interval_end_utc",
                    "is_missing",
                    "status_severity_description",
                    "reason",
                    "is_planned",
                ],
                [
                    [
                        "2026-12-10 08:00:00.000000",
                        "2026-12-10 09:00:00.000000",
                        "false",
                        "Severe Delays",
                        "Severe delays due to a signal failure",
                        "false",
                    ],
                    [
                        "2026-12-10 09:00:00.000000",
                        "2026-12-10 09:05:00.000000",
                        "true",
                        None,
                        None,
                        None,
                    ],
                ],
            ),
            "stg_line_arrival_polls": FakeResult(
                ["polled_at"], [["2026-12-10 08:00:05.000000"], ["2026-12-10 08:01:05.000000"]]
            ),
        }
    )
    day = source.read_day(athena, "central", date(2026, 12, 10))
    assert day.passes == (
        source.Pass("inbound", "STD", "101", datetime(2026, 12, 10, 8, 30, tzinfo=UTC)),
    )
    assert day.status[0].severity_description == "Severe Delays"
    assert day.status[0].is_planned is False
    assert day.status[1].is_missing is True
    assert day.status[1].is_planned is None
    assert len(day.polled_at) == 2
    assert day.bytes_scanned == 3000


def test_reference_needs_a_route_sequence() -> None:
    athena = FakeAthena(
        {
            "dim_line_station_role": FakeResult(
                ["naptan_id", "station_name", "is_terminus"], [["STD", "Stratford", "false"]]
            ),
            "stg_route_sequence": FakeResult(
                ["direction", "route_ordinal", "stop_sequence", "naptan_id"], []
            ),
        }
    )
    with pytest.raises(ValueError, match="no route sequence"):
        source.read_reference(athena, "central")
