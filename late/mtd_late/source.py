"""Read one line's data for the late-trip checker from Athena.

Read-only SELECTs, one line and one London day at a time, so each query
reads one partition of the passes table. dbt works out every pass; this only
copies them (ADR-022).
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from mtd_late.gaps import READ_MARGIN
from mtd_late.londontime import day_bounds


class Result(Protocol):
    """What a query returns: mind_the_data.ops.athena's QueryResult has this shape.

    Kept structural so the web image, which carries no collector code, can
    import the store.
    """

    @property
    def columns(self) -> Sequence[str]: ...

    @property
    def rows(self) -> Sequence[Sequence[str | None]]: ...

    @property
    def bytes_scanned(self) -> int: ...


Query = Callable[[str], Result]
LINE_ID = re.compile(r"^[a-z0-9-]+$")


@dataclass(frozen=True)
class Station:
    station_id: str
    station_name: str
    is_terminus: bool


@dataclass(frozen=True)
class RouteStop:
    direction: str
    route_ordinal: int
    stop_sequence: int
    station_id: str


@dataclass(frozen=True)
class Pass:
    direction: str
    station_id: str
    vehicle_id: str
    pass_time: datetime


@dataclass(frozen=True)
class StatusInterval:
    starts_at: datetime
    ends_at: datetime
    is_missing: bool
    severity_description: str | None
    reason: str | None
    is_planned: bool | None


@dataclass(frozen=True)
class DayData:
    line_id: str
    london_date: date
    passes: tuple[Pass, ...]
    status: tuple[StatusInterval, ...]
    polled_at: tuple[datetime, ...]
    bytes_scanned: int


def check_line_id(line_id: str) -> str:
    """Line ids go into SQL text, so only plain TfL ids are accepted."""
    if not LINE_ID.fullmatch(line_id):
        raise ValueError(f"not a line id: {line_id!r}")
    return line_id


def parse_timestamp(text: str) -> datetime:
    """An Athena timestamp, UTC: '2026-11-18 00:00:12.000000', with or without ' UTC'."""
    value = text.strip().removesuffix(" UTC").replace(" ", "T", 1)
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def parse_bool(text: str | None) -> bool | None:
    if text is None or text == "":
        return None
    if text not in ("true", "false"):
        raise ValueError(f"not a boolean: {text!r}")
    return text == "true"


def _ts(moment: datetime) -> str:
    return f"timestamp '{moment.astimezone(UTC):%Y-%m-%d %H:%M:%S}'"


def _rows(result: Result) -> list[dict[str, str | None]]:
    return [dict(zip(result.columns, row, strict=True)) for row in result.rows]


def _text(row: dict[str, str | None], column: str) -> str:
    value = row[column]
    if value is None:
        raise ValueError(f"{column} is null")
    return value


def stations_sql(line_id: str) -> str:
    return f"""
select
    roles.naptan_id,
    coalesce(stations.station_name, stations.tfl_station_name, roles.naptan_id) as station_name,
    roles.is_terminus
from dim_line_station_role as roles
left join dim_station as stations on roles.naptan_id = stations.naptan_id
where roles.line_id = '{check_line_id(line_id)}'
"""


def route_stops_sql(line_id: str) -> str:
    # The latest fetch per direction, as dim_line_station_role reads them.
    return f"""
with latest_fetches as (
    select
        direction,
        max_by(poll_id, polled_at) as poll_id,
        max_by(request_path, polled_at) as request_path
    from stg_route_sequence
    where line_id = '{check_line_id(line_id)}'
    group by direction
)

select
    stops.direction,
    stops.route_ordinal,
    stops.stop_sequence,
    stops.naptan_id
from stg_route_sequence as stops
inner join latest_fetches
    on
        stops.poll_id = latest_fetches.poll_id
        and stops.request_path = latest_fetches.request_path
        and stops.direction = latest_fetches.direction
where stops.line_id = '{check_line_id(line_id)}'
"""


def passes_sql(line_id: str, day: date) -> str:
    return f"""
select direction, naptan_id, vehicle_id, pass_time
from int_station_vehicle_passes
where
    line_id = '{check_line_id(line_id)}'
    and london_date = date '{day.isoformat()}'
    and direction is not null
    and vehicle_id is not null
"""


def status_sql(line_id: str, day: date) -> str:
    """Every status run that overlaps the day, split where TfL's reason changes.

    int_status_intervals keeps only a run's first reason, and TfL often changes
    the reason within one status. The refund outlook reads every reason given
    during a trip, so each run is cut into pieces of one reason, from the
    minutes of int_line_minute_status. The runs come whole from
    int_status_intervals, so a piece starts at the same minute whichever day's
    load reads it, and the store keeps it once under that start.
    """
    start, end = day_bounds(day)
    line = check_line_id(line_id)
    return f"""
with runs as (
    select
        interval_start_utc,
        interval_end_utc,
        is_missing,
        status_severity_description,
        is_planned
    from int_status_intervals
    where
        line_id = '{line}'
        and interval_start_utc < {_ts(end)}
        and interval_end_utc > {_ts(start)}
),

run_minutes as (
    select
        runs.interval_start_utc as run_start,
        minutes.minute_utc,
        minutes.reason
    from runs
    inner join int_line_minute_status as minutes
        on
            minutes.line_id = '{line}'
            and minutes.minute_utc >= runs.interval_start_utc
            and minutes.minute_utc < runs.interval_end_utc
),

pieces as (
    select
        run_start,
        minute_utc,
        reason,
        row_number() over (partition by run_start order by minute_utc)
        - row_number() over (partition by run_start, reason order by minute_utc) as piece
    from run_minutes
)

select
    min(pieces.minute_utc) as interval_start_utc,
    date_add('minute', 1, max(pieces.minute_utc)) as interval_end_utc,
    arbitrary(runs.is_missing) as is_missing,
    arbitrary(runs.status_severity_description) as status_severity_description,
    arbitrary(pieces.reason) as reason,
    arbitrary(runs.is_planned) as is_planned
from pieces
inner join runs on pieces.run_start = runs.interval_start_utc
group by pieces.run_start, pieces.reason, pieces.piece
having
    min(pieces.minute_utc) < {_ts(end)}
    and date_add('minute', 1, max(pieces.minute_utc)) > {_ts(start)}
"""


def polls_sql(line_id: str, day: date) -> str:
    start, end = day_bounds(day)
    first, last = start - READ_MARGIN, end + READ_MARGIN
    # dt is the UTC date of the raw partition; the day and its margins fall
    # within these UTC dates in either season.
    return f"""
select polled_at
from stg_line_arrival_polls
where
    request_path = '/Line/{check_line_id(line_id)}/Arrivals'
    and is_ok
    and dt between date '{(day - timedelta(days=1)).isoformat()}'
    and date '{(day + timedelta(days=1)).isoformat()}'
    and polled_at >= {_ts(first)}
    and polled_at < {_ts(last)}
"""


def read_reference(query: Query, line_id: str) -> tuple[list[Station], list[RouteStop]]:
    stations = [
        Station(
            station_id=_text(row, "naptan_id"),
            station_name=_text(row, "station_name"),
            is_terminus=parse_bool(row["is_terminus"]) is True,
        )
        for row in _rows(query(stations_sql(line_id)))
    ]
    stops = [
        RouteStop(
            direction=_text(row, "direction"),
            route_ordinal=int(_text(row, "route_ordinal")),
            stop_sequence=int(_text(row, "stop_sequence")),
            station_id=_text(row, "naptan_id"),
        )
        for row in _rows(query(route_stops_sql(line_id)))
    ]
    if not stops:
        raise ValueError(f"no route sequence for {line_id}")
    return stations, stops


def read_day(query: Query, line_id: str, day: date) -> DayData:
    passes_result = query(passes_sql(line_id, day))
    status_result = query(status_sql(line_id, day))
    polls_result = query(polls_sql(line_id, day))
    passes = tuple(
        Pass(
            direction=_text(row, "direction"),
            station_id=_text(row, "naptan_id"),
            vehicle_id=_text(row, "vehicle_id"),
            pass_time=parse_timestamp(_text(row, "pass_time")),
        )
        for row in _rows(passes_result)
    )
    status = tuple(
        StatusInterval(
            starts_at=parse_timestamp(_text(row, "interval_start_utc")),
            ends_at=parse_timestamp(_text(row, "interval_end_utc")),
            is_missing=parse_bool(row["is_missing"]) is True,
            severity_description=row["status_severity_description"],
            reason=row["reason"] or None,
            is_planned=parse_bool(row["is_planned"]),
        )
        for row in _rows(status_result)
    )
    polled_at = tuple(parse_timestamp(_text(row, "polled_at")) for row in _rows(polls_result))
    scanned = sum(r.bytes_scanned for r in (passes_result, status_result, polls_result))
    return DayData(line_id, day, passes, status, polled_at, scanned)
