{{
    config(
        materialized='table',
    )
}}

-- Scheduled service per line, measurement station, direction, day type and
-- service-day hour, from the weekly TfL timetables (stg_timetable), with
-- seed_line_frequencies for station-directions TfL has no timetable for.
--
-- Hours are TfL's London service-day clock: 24 to 27 are the small hours of
-- the next calendar day. Rows of two service days can fall in one London
-- hour (Friday's Night Tube hour 27 and Saturday's hour 3), so the headway
-- sums are kept additive: int_headways adds the rows it matches instead of
-- choosing one. A gap belongs to the hour of the departure that ends it
-- (DECISIONS.md D30), and gaps are not formed across two schedules.
--
-- A schedule named for one weekday ("Tuesdays") carries that weekday in
-- iso_day_of_week and applies on it only; a schedule for the whole day type
-- leaves it null (D67). Summing the single-weekday schedules of one day
-- type would give each of its days several days of trains, so the rows keep
-- the weekday apart. Where a timetable version has both kinds for a day
-- type, the single-weekday schedule wins on its own weekday and the generic
-- one covers the day type's other weekdays, as one row for each: a day then
-- matches exactly one schedule and no train is counted twice.
--
-- A version can leave a weekday of a day type it has schedules for with no
-- schedule at all: on 30 November 2026 TfL renamed some stops' weekday
-- schedule "Mondays" (with "Friday" beside it), so Tuesday to Thursday had
-- none until the next weekly fetch. Such a weekday takes the schedule of
-- the most recent earlier version of the same timetable that covers it,
-- flagged `is_carried_forward` (D79). With no earlier version to take it
-- from, the weekday stays a gap for the coverage tests to catch.
--
-- Rebuilt in full each run (ADR-012, extended to this model in D24): the
-- timetables are a few hundred thousand rows a year, and a seed edit then
-- reaches every version.

with fetches as (
    -- The latest successful fetch of each timetable per UTC day; a day's
    -- fetch replaces the previous version from that day (D32).
    select
        line_id,
        departure_stop_id,
        direction,
        dt as fetched_dt,
        max(polled_at) as fetched_at,
        max_by(poll_id, polled_at) as poll_id
    from {{ ref('stg_timetable') }}
    where dt >= date '{{ var("raw_start_date") }}'
    group by line_id, departure_stop_id, direction, dt
),

versions as (
    select
        line_id,
        departure_stop_id,
        direction,
        poll_id,
        fetched_dt,
        fetched_at,
        -- The first fetch also covers the days collected before it.
        if(
            row_number() over (
                partition by line_id, departure_stop_id, direction order by fetched_dt
            ) = 1,
            null,
            fetched_dt
        ) as valid_from,
        lead(fetched_dt) over (
            partition by line_id, departure_stop_id, direction order by fetched_dt
        ) as valid_to
    from fetches
),

departures as (
    select
        versions.line_id,
        versions.departure_stop_id,
        versions.direction,
        versions.valid_from,
        versions.valid_to,
        versions.fetched_at,
        timetable.schedule_name,
        day_types.day_type,
        day_types.iso_day_of_week,
        timetable.departure_minute_of_service_day
    from versions
    inner join {{ ref('stg_timetable') }} as timetable
        on
            versions.poll_id = timetable.poll_id
            and versions.fetched_dt = timetable.dt
            and versions.line_id = timetable.line_id
            and versions.departure_stop_id = timetable.departure_stop_id
            and versions.direction = timetable.direction
    inner join {{ ref('timetable_schedule_day_types') }} as day_types
        on timetable.schedule_name = day_types.schedule_name
    where timetable.dt >= date '{{ var("raw_start_date") }}'
),

gaps as (
    -- Every listed journey counts, including two in one minute (D31): TfL
    -- gives whole minutes, so their gap is under a minute, entered as 0.
    select
        line_id,
        departure_stop_id,
        direction,
        valid_from,
        valid_to,
        fetched_at,
        schedule_name,
        day_type,
        iso_day_of_week,
        departure_minute_of_service_day / 60 as service_hour,
        departure_minute_of_service_day - lag(departure_minute_of_service_day) over (
            partition by
                line_id, departure_stop_id, direction, valid_from, day_type, schedule_name
            order by departure_minute_of_service_day
        ) as headway_minutes
    from departures
),

pooled as (
    select
        line_id,
        departure_stop_id as naptan_id,
        direction,
        day_type,
        iso_day_of_week,
        service_hour,
        valid_from,
        valid_to,
        'timetable' as schedule_source,
        count(*) as scheduled_departures,
        count(headway_minutes) as headway_count,
        coalesce(sum(60e0 * headway_minutes), 0e0) as sum_headway_seconds,
        coalesce(sum(3600e0 * headway_minutes * headway_minutes), 0e0)
            as sum_headway_squared_seconds,
        -- An hour whose only gaps are same-minute pairs has no usable
        -- scheduled headway: 0 would make every observed gap "long".
        nullif(60e0 * max(headway_minutes), 0e0) as max_headway_seconds,
        max(schedule_name) as source_detail,
        max(fetched_at) as timetable_fetched_at
    from gaps
    group by
        line_id,
        departure_stop_id,
        direction,
        day_type,
        iso_day_of_week,
        service_hour,
        valid_from,
        valid_to
),

-- The weekdays each version has a schedule of their own for, per day type.
specific_flags as (
    select
        line_id,
        naptan_id,
        direction,
        day_type,
        valid_from,
        array_agg(distinct iso_day_of_week) as specific_weekdays
    from pooled
    where iso_day_of_week is not null
    group by
        line_id,
        naptan_id,
        direction,
        day_type,
        valid_from
),

flagged as (
    -- valid_from is null for a timetable's first version; the sentinel lets
    -- that version meet its own flags in an equality join.
    select
        pooled.*,
        specific_flags.specific_weekdays,
        coalesce(cardinality(specific_flags.specific_weekdays), 0)
            as specific_weekday_count
    from pooled
    left join specific_flags
        on
            pooled.line_id = specific_flags.line_id
            and pooled.naptan_id = specific_flags.naptan_id
            and pooled.direction = specific_flags.direction
            and pooled.day_type = specific_flags.day_type
            and coalesce(pooled.valid_from, date '1900-01-01')
            = coalesce(specific_flags.valid_from, date '1900-01-01')
),

own_schedules as (
    -- Single-weekday rows, and generic rows of a day type with no
    -- single-weekday schedule in the version, as they are.
    select
        line_id,
        naptan_id,
        direction,
        day_type,
        iso_day_of_week,
        service_hour,
        valid_from,
        valid_to,
        scheduled_departures,
        headway_count,
        sum_headway_seconds,
        sum_headway_squared_seconds,
        max_headway_seconds,
        schedule_source,
        source_detail,
        timetable_fetched_at
    from flagged
    where
        iso_day_of_week is not null
        or specific_weekday_count = 0

    union all

    -- A generic row of a day type that has single-weekday schedules: one
    -- copy for each weekday of the day type that has none of its own.
    select
        flagged.line_id,
        flagged.naptan_id,
        flagged.direction,
        flagged.day_type,
        weekdays.iso_day_of_week,
        flagged.service_hour,
        flagged.valid_from,
        flagged.valid_to,
        flagged.scheduled_departures,
        flagged.headway_count,
        flagged.sum_headway_seconds,
        flagged.sum_headway_squared_seconds,
        flagged.max_headway_seconds,
        flagged.schedule_source,
        flagged.source_detail,
        flagged.timetable_fetched_at
    from flagged
    inner join {{ ref('day_types') }} as weekdays
        on flagged.day_type = weekdays.day_type
    where
        flagged.iso_day_of_week is null
        and flagged.specific_weekday_count > 0
        and not contains(flagged.specific_weekdays, weekdays.iso_day_of_week)
),

-- Each version's weekdays that resolve to a schedule, per day type.
covered_weekdays as (
    select distinct
        own_schedules.line_id,
        own_schedules.naptan_id,
        own_schedules.direction,
        own_schedules.valid_from,
        own_schedules.day_type,
        weekdays.iso_day_of_week
    from own_schedules
    inner join {{ ref('day_types') }} as weekdays
        on
            own_schedules.day_type = weekdays.day_type
            and (
                own_schedules.iso_day_of_week is null
                or own_schedules.iso_day_of_week = weekdays.iso_day_of_week
            )
),

version_day_types as (
    select distinct
        line_id,
        naptan_id,
        direction,
        valid_from,
        valid_to,
        day_type
    from own_schedules
),

-- Weekdays of a day type the version has schedules for, but none on that
-- weekday.
uncovered_weekdays as (
    select
        versions.line_id,
        versions.naptan_id,
        versions.direction,
        versions.valid_from,
        versions.valid_to,
        versions.day_type,
        weekdays.iso_day_of_week
    from version_day_types as versions
    inner join {{ ref('day_types') }} as weekdays
        on versions.day_type = weekdays.day_type
    left join covered_weekdays as covered
        on
            versions.line_id = covered.line_id
            and versions.naptan_id = covered.naptan_id
            and versions.direction = covered.direction
            and versions.day_type = covered.day_type
            and weekdays.iso_day_of_week = covered.iso_day_of_week
            and coalesce(versions.valid_from, date '1900-01-01')
            = coalesce(covered.valid_from, date '1900-01-01')
    where covered.line_id is null
),

-- The most recent earlier version that covers the weekday from its own
-- schedules. The first version (null valid_from) is the earliest of all
-- and has nothing to take from.
carry_sources as (
    select
        uncovered.line_id,
        uncovered.naptan_id,
        uncovered.direction,
        uncovered.valid_from,
        uncovered.valid_to,
        uncovered.day_type,
        uncovered.iso_day_of_week,
        covered.valid_from as source_valid_from,
        row_number() over (
            partition by
                uncovered.line_id,
                uncovered.naptan_id,
                uncovered.direction,
                uncovered.valid_from,
                uncovered.day_type,
                uncovered.iso_day_of_week
            order by covered.valid_from desc nulls last
        ) as recency
    from uncovered_weekdays as uncovered
    inner join covered_weekdays as covered
        on
            uncovered.line_id = covered.line_id
            and uncovered.naptan_id = covered.naptan_id
            and uncovered.direction = covered.direction
            and uncovered.day_type = covered.day_type
            and uncovered.iso_day_of_week = covered.iso_day_of_week
            and (covered.valid_from is null or uncovered.valid_from > covered.valid_from)
    where uncovered.valid_from is not null
),

-- The source version's rows for that weekday, under the newer version's
-- validity and pinned to the weekday.
carried as (
    select
        sources.line_id,
        sources.naptan_id,
        sources.direction,
        sources.day_type,
        sources.iso_day_of_week,
        own_schedules.service_hour,
        sources.valid_from,
        sources.valid_to,
        own_schedules.scheduled_departures,
        own_schedules.headway_count,
        own_schedules.sum_headway_seconds,
        own_schedules.sum_headway_squared_seconds,
        own_schedules.max_headway_seconds,
        own_schedules.schedule_source,
        own_schedules.source_detail,
        own_schedules.timetable_fetched_at,
        true as is_carried_forward,
        sources.source_valid_from as carried_from_valid_from
    from carry_sources as sources
    inner join own_schedules
        on
            sources.line_id = own_schedules.line_id
            and sources.naptan_id = own_schedules.naptan_id
            and sources.direction = own_schedules.direction
            and sources.day_type = own_schedules.day_type
            and coalesce(sources.source_valid_from, date '1900-01-01')
            = coalesce(own_schedules.valid_from, date '1900-01-01')
            and (
                own_schedules.iso_day_of_week is null
                or sources.iso_day_of_week = own_schedules.iso_day_of_week
            )
    where sources.recency = 1
),

timetabled as (
    select
        *,
        false as is_carried_forward,
        cast(null as date) as carried_from_valid_from
    from own_schedules
    union all
    select * from carried
),

timetabled_directions as (
    select distinct
        line_id,
        departure_stop_id as naptan_id,
        direction
    from {{ ref('stg_timetable') }}
    where dt >= date '{{ var("raw_start_date") }}'
),

-- A flat frequency f gives f gaps of 3600 / f seconds in each hour.
fallback as (
    select
        frequencies.line_id,
        frequencies.naptan_id,
        directions.direction,
        frequencies.day_type,
        cast(null as integer) as iso_day_of_week,
        hours.service_hour,
        cast(null as date) as valid_from,
        cast(null as date) as valid_to,
        cast(frequencies.trains_per_hour as bigint) as scheduled_departures,
        cast(frequencies.trains_per_hour as bigint) as headway_count,
        3600e0 as sum_headway_seconds,
        3600e0 * 3600e0 / frequencies.trains_per_hour as sum_headway_squared_seconds,
        3600e0 / frequencies.trains_per_hour as max_headway_seconds,
        'seed_line_frequencies' as schedule_source,
        frequencies.source as source_detail,
        cast(null as timestamp(6)) as timetable_fetched_at,
        false as is_carried_forward,
        cast(null as date) as carried_from_valid_from
    from {{ ref('seed_line_frequencies') }} as frequencies
    cross join unnest(array['inbound', 'outbound']) as directions (direction)
    cross join
        unnest(sequence(frequencies.from_hour, frequencies.to_hour - 1))
            as hours (service_hour)
    left join timetabled_directions
        on
            frequencies.line_id = timetabled_directions.line_id
            and frequencies.naptan_id = timetabled_directions.naptan_id
            and directions.direction = timetabled_directions.direction
    where
        frequencies.direction in (directions.direction, 'both')
        and timetabled_directions.line_id is null
        and frequencies.trains_per_hour > 0
),

combined as (
    select * from timetabled
    union all
    select * from fallback
)

select
    line_id,
    naptan_id,
    direction,
    day_type,
    iso_day_of_week,
    service_hour,
    service_hour % 24 as london_hour,
    service_hour >= 24 as is_next_calendar_day,
    valid_from,
    valid_to,
    scheduled_departures,
    headway_count,
    sum_headway_seconds,
    sum_headway_squared_seconds,
    if(sum_headway_seconds > 0, sum_headway_seconds / headway_count) as mean_headway_seconds,
    max_headway_seconds,
    -- PLAN 7.3: expected wait for a passenger arriving at random.
    if(sum_headway_seconds > 0, sum_headway_squared_seconds / (2 * sum_headway_seconds))
        as scheduled_average_wait_seconds,
    schedule_source,
    schedule_source = 'seed_line_frequencies' as is_fallback,
    source_detail,
    timetable_fetched_at,
    is_carried_forward,
    carried_from_valid_from,
    {{ row_key([
        'line_id',
        'naptan_id',
        'direction',
        'day_type',
        'iso_day_of_week',
        'service_hour',
        'valid_from',
    ]) }}
        as scheduled_headway_key
from combined
