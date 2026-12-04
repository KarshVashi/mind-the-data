{{ config(materialized='table', tags=['station']) }}

-- Run times between adjacent stations per London week, line, direction,
-- segment and time band (D72): what the journey file publishes. The runs
-- are int_segment_run_times; each is put in the time band of its departure
-- pass at the first station (London time, the time_bands seed, as for the
-- league's time weights).
--
-- The spine is every segment ever run on the line (any week) times every
-- time band, for each week the line has a run. A segment and band with no
-- run that week is a row with 0 runs, `not_measured` and `no_runs`, so a
-- reader is told it was not measured rather than finding nothing.
--
-- measured_status, in order:
--   withheld / shared_section_misfiled: a line in
--     `measured_view_withheld_lines` (D52). Its boards misfile trains
--     between the Circle and the Hammersmith & City, so a vehicle can be
--     followed onto the other line's stations.
--   not_measured / partial_week: the line's runs cover fewer than
--     `segment_min_days_with_runs` London days of the week (the feed started
--     or stopped part way, or the line did not run on a day), so a figure
--     would describe part of a week.
--   not_measured / no_runs: no run in the week and band.
--   not_measured / too_few_runs: under `segment_min_runs` runs.
--   not_measured / implausible_run_time: the band's median run is more
--     than `segment_max_timetable_ratio` times the slowest run TfL's
--     timetables give for the segment (D72, 2026-12-04). Two causes were
--     found in week 48 of 2026, both in the feed, not on the track: on the
--     Piccadilly between Alperton and Park Royal eastbound, the boards from
--     Park Royal on list each train under the id of the train in front, so
--     a pass pairs with the next train's (about 13 minutes); at Woodford,
--     a Central train from Roding Valley that reverses for Hainault is
--     listed inbound as it leaves, so its arrival at Roding Valley pairs
--     with that departure. A segment with no timetable is not checked.
--   measured: otherwise.
-- Percentiles are given only when measured, and are nearest-rank on the
-- exact values (always a run that happened), as in
-- rpt_segment_run_times_weekly. paired_share is the runs over the
-- vehicle-id passes at the first station in the same week, direction and
-- band: the coverage figure for lines with partial ids.
--
-- Times are arrival to arrival, one dwell included, at about a minute's
-- resolution at each end (D72). Not a timetable comparison.

with runs as (
    select
        line_id,
        direction,
        from_naptan_id,
        to_naptan_id,
        run_seconds,
        timetabled_run_seconds,
        {{ london_local('from_pass_time') }} as from_london_ts
    from {{ ref('int_segment_run_times') }}
),

banded_runs as (
    select
        runs.line_id,
        runs.direction,
        runs.from_naptan_id,
        runs.to_naptan_id,
        runs.run_seconds,
        bands.time_band,
        cast(date_trunc('week', runs.from_london_ts) as date) as week_start
    from runs
    inner join {{ ref('day_types') }} as day_info
        on day_of_week(runs.from_london_ts) = day_info.iso_day_of_week
    inner join {{ ref('time_bands') }} as bands
        on
            day_info.day_class = bands.day_class
            and hour(runs.from_london_ts) * 60 + minute(runs.from_london_ts)
            >= bands.band_start_minute
            and hour(runs.from_london_ts) * 60 + minute(runs.from_london_ts)
            < bands.band_end_minute
),

segments_seen as (
    select
        line_id,
        direction,
        from_naptan_id,
        to_naptan_id,
        max(timetabled_run_seconds) as timetabled_run_seconds
    from runs
    group by line_id, direction, from_naptan_id, to_naptan_id
),

line_weeks as (
    select
        line_id,
        week_start,
        count(distinct day_of_week(from_london_ts)) as days_with_runs
    from (
        select
            line_id,
            from_london_ts,
            cast(date_trunc('week', from_london_ts) as date) as week_start
        from runs
    ) as dated_runs
    group by line_id, week_start
),

all_bands as (
    select distinct time_band
    from {{ ref('time_bands') }}
),

spine as (
    select
        line_weeks.week_start,
        line_weeks.days_with_runs,
        segments_seen.line_id,
        segments_seen.direction,
        segments_seen.from_naptan_id,
        segments_seen.to_naptan_id,
        segments_seen.timetabled_run_seconds,
        all_bands.time_band
    from segments_seen
    inner join line_weeks
        on segments_seen.line_id = line_weeks.line_id
    cross join all_bands
),

band_stats as (
    select
        line_id,
        direction,
        from_naptan_id,
        to_naptan_id,
        week_start,
        time_band,
        count(*) as runs,
        array_sort(array_agg(run_seconds)) as sorted_seconds
    from banded_runs
    group by line_id, direction, from_naptan_id, to_naptan_id, week_start, time_band
),

from_stations as (
    -- One row per first station: a junction starts several segments.
    select distinct
        line_id,
        direction,
        from_naptan_id
    from segments_seen
),

first_station_passes as (
    select
        vehicle_passes.line_id,
        vehicle_passes.direction,
        vehicle_passes.naptan_id,
        {{ london_local('vehicle_passes.pass_time') }} as london_ts
    from {{ ref('int_station_vehicle_passes') }} as vehicle_passes
    inner join from_stations
        on
            vehicle_passes.line_id = from_stations.line_id
            and vehicle_passes.direction = from_stations.direction
            and vehicle_passes.naptan_id = from_stations.from_naptan_id
),

band_passes as (
    select
        station_passes.line_id,
        station_passes.direction,
        station_passes.naptan_id,
        bands.time_band,
        cast(date_trunc('week', station_passes.london_ts) as date) as week_start,
        count(*) as pass_count
    from first_station_passes as station_passes
    inner join {{ ref('day_types') }} as day_info
        on day_of_week(station_passes.london_ts) = day_info.iso_day_of_week
    inner join {{ ref('time_bands') }} as bands
        on
            day_info.day_class = bands.day_class
            and hour(station_passes.london_ts) * 60 + minute(station_passes.london_ts)
            >= bands.band_start_minute
            and hour(station_passes.london_ts) * 60 + minute(station_passes.london_ts)
            < bands.band_end_minute
    group by
        station_passes.line_id,
        station_passes.direction,
        station_passes.naptan_id,
        bands.time_band,
        cast(date_trunc('week', station_passes.london_ts) as date)
),

joined as (
    select
        spine.week_start,
        spine.line_id,
        spine.direction,
        spine.from_naptan_id,
        spine.to_naptan_id,
        spine.time_band,
        spine.days_with_runs,
        spine.timetabled_run_seconds,
        coalesce(band_stats.runs, 0) as runs,
        band_stats.sorted_seconds,
        element_at(band_stats.sorted_seconds, cast(ceil(0.5e0 * band_stats.runs) as integer))
            as median_seconds,
        band_passes.pass_count,
        contains(
            array[
                {%- for withheld_line in var('measured_view_withheld_lines') %}
                    '{{ withheld_line }}'{{ ',' if not loop.last }}
                {%- endfor %}
            ],
            spine.line_id
        ) as is_withheld_line
    from spine
    left join band_stats
        on
            spine.line_id = band_stats.line_id
            and spine.direction = band_stats.direction
            and spine.from_naptan_id = band_stats.from_naptan_id
            and spine.to_naptan_id = band_stats.to_naptan_id
            and spine.week_start = band_stats.week_start
            and spine.time_band = band_stats.time_band
    left join band_passes
        on
            spine.line_id = band_passes.line_id
            and spine.direction = band_passes.direction
            and spine.from_naptan_id = band_passes.naptan_id
            and spine.week_start = band_passes.week_start
            and spine.time_band = band_passes.time_band
),

judged as (
    select
        *,
        case
            when is_withheld_line then 'withheld'
            when days_with_runs < {{ var('segment_min_days_with_runs') }} then 'not_measured'
            when runs < {{ var('segment_min_runs') }} then 'not_measured'
            when
                median_seconds
                > {{ var('segment_max_timetable_ratio') }} * timetabled_run_seconds
                then 'not_measured'
            else 'measured'
        end as measured_status,
        case
            when is_withheld_line then 'shared_section_misfiled'
            when days_with_runs < {{ var('segment_min_days_with_runs') }} then 'partial_week'
            when runs = 0 then 'no_runs'
            when runs < {{ var('segment_min_runs') }} then 'too_few_runs'
            when
                median_seconds
                > {{ var('segment_max_timetable_ratio') }} * timetabled_run_seconds
                then 'implausible_run_time'
        end as measured_withheld_reason
    from joined
)

select
    {{ row_key([
        'line_id', 'direction', 'from_naptan_id', 'to_naptan_id', 'week_start', 'time_band',
    ]) }}
        as segment_band_week_key,
    week_start,
    cast(year_of_week(week_start) as varchar)
    || '-W'
    || lpad(cast(week_of_year(week_start) as varchar), 2, '0') as iso_week,
    line_id,
    direction,
    from_naptan_id,
    to_naptan_id,
    time_band,
    days_with_runs,
    cast(runs as bigint) as runs,
    if(measured_status = 'measured', median_seconds) as p50_seconds,
    if(
        measured_status = 'measured',
        element_at(sorted_seconds, cast(ceil(0.9e0 * runs) as integer))
    ) as p90_seconds,
    if(pass_count > 0, 1e0 * runs / pass_count) as paired_share,
    contains(
        array[
            {%- for partial_line in var('segment_partial_id_lines') %}
                '{{ partial_line }}'{{ ',' if not loop.last }}
            {%- endfor %}
        ],
        line_id
    ) as is_partial_id_line,
    cast(timetabled_run_seconds as bigint) as timetabled_run_seconds,
    measured_status,
    measured_withheld_reason
from judged
