-- Tagged `station`: prod builds it in the station step, whose failure never
-- fails the line-level build. Read by rpt_segment_run_times_banded, which the
-- journey file publishes (D72, pending).
{{ config(materialized='table', tags=['station']) }}

-- Station-to-station run times (D72): consecutive passes of one vehicle on
-- one line and direction at stations that are next to each other in the
-- line's route sequence, from vehicle ids on the every-station feed
-- (int_station_vehicle_passes). Only lines that link by vehicle id
-- (seed_vehicle_id_lines, D27) are read, so District, DLR and the lines
-- with trip ids are out.
--
-- A pair is dropped when it is not adjacent (a station's pass was missed, or
-- a train ran past it), when the direction changes (a turnback), when the
-- passes are not strictly ordered, or when they are further apart than
-- `segment_max_run_seconds` (a layover or a lost id).
--
-- A station the line's trains run through by timetable is not a stop
-- (D72, 2026-12-04): TfL's route sequence lists Willesden Green on the
-- Metropolitan, whose trains run through it between Wembley Park and
-- Finchley Road, and its boards show some of them. A station is run through
-- when a TfL timetable stopping pattern on the line calls at the stations
-- either side of it, one straight after the other, and no pattern on the
-- line calls at it. Its passes are left out and the stations either side
-- are adjacent, so the run is Wembley Park to Finchley Road. A station some
-- trains call at (the Piccadilly at Turnham Green) stays a stop. Only a
-- single run-through station is found: two in a row would need a pattern
-- calling at stations three apart on the route, which is not looked for.
--
-- timetabled_run_seconds is the slowest run any TfL stopping pattern on the
-- line gives between the two stations (whole minutes, as TfL publishes
-- them), null when no timetable has the pair or gives it 0 minutes. rpt_segment_run_times_banded
-- uses it to withhold a band whose runs are not believable.
--
-- A pass is the expected arrival at the train's last sighting, so a run
-- holds one dwell, at an end that depends on how long the board keeps a
-- train listed at the platform; it has not been checked against the
-- timetable. Resolution is the board's, about a minute at each end.
-- Passes with the same time are ordered by direction then station id, which
-- is deterministic but not route order; a tie can cost a run, never invent
-- one. Adjacency uses the latest route sequence, so history can change if
-- TfL changes a route.
--
-- Rebuilt in full over every pass. int_station_vehicle_passes is small (about
-- 120 MB of Parquet in prod at the end of November 2026, growing about
-- 250 MB a month), far under the workgroup's 10 GiB scan limit; bound it by
-- date if that changes.

with latest_fetches as (
    -- The latest fetch of each line and direction, as in dim_station.
    select
        line_id,
        direction,
        max_by(poll_id, polled_at) as poll_id,
        max_by(request_path, polled_at) as request_path
    from {{ ref('stg_route_sequence') }}
    where dt >= date '{{ var("raw_start_date") }}'
    group by line_id, direction
),

latest_route_stops as (
    select
        route_stops.line_id,
        route_stops.direction,
        route_stops.naptan_id,
        route_stops.poll_id,
        route_stops.request_path,
        route_stops.route_ordinal,
        route_stops.stop_sequence,
        lag(route_stops.naptan_id) over route_order as previous_naptan_id,
        lead(route_stops.naptan_id) over route_order as next_naptan_id
    from {{ ref('stg_route_sequence') }} as route_stops
    inner join latest_fetches
        on
            route_stops.poll_id = latest_fetches.poll_id
            and route_stops.request_path = latest_fetches.request_path
    where route_stops.dt >= date '{{ var("raw_start_date") }}'
    window route_order as (
        partition by route_stops.poll_id, route_stops.request_path, route_stops.route_ordinal
        order by route_stops.stop_sequence
    )
),

pattern_calls as (
    -- Consecutive calls of every TfL timetable stopping pattern, with the
    -- timetabled minutes between them; a pattern's first call follows its
    -- departure station.
    select
        line_id,
        stop_id as to_naptan_id,
        coalesce(lag(stop_id) over pattern_order, departure_stop_id) as from_naptan_id,
        minutes_to_arrival
        - coalesce(lag(minutes_to_arrival) over pattern_order, 0e0) as run_minutes
    from {{ ref('stg_timetable_stop_intervals') }}
    where dt >= date '{{ var("raw_start_date") }}'
    window pattern_order as (
        partition by poll_id, request_path, route_ordinal, interval_ordinal
        order by stop_ordinal
    )
),

timetabled_pairs as (
    select
        line_id,
        from_naptan_id,
        to_naptan_id,
        -- Whole minutes can put two calls at the same minute; a run of 0
        -- would rule out every band, so the pair is left unchecked.
        if(max(run_minutes) > 0, max(run_minutes) * 60) as timetabled_run_seconds
    from pattern_calls
    group by line_id, from_naptan_id, to_naptan_id
),

called_stations as (
    select distinct
        line_id,
        from_naptan_id as naptan_id
    from timetabled_pairs
    union
    select distinct
        line_id,
        to_naptan_id as naptan_id
    from timetabled_pairs
),

run_through_stations as (
    select distinct
        latest_route_stops.line_id,
        latest_route_stops.naptan_id
    from latest_route_stops
    inner join timetabled_pairs
        on
            latest_route_stops.line_id = timetabled_pairs.line_id
            and latest_route_stops.previous_naptan_id = timetabled_pairs.from_naptan_id
            and latest_route_stops.next_naptan_id = timetabled_pairs.to_naptan_id
    left join called_stations
        on
            latest_route_stops.line_id = called_stations.line_id
            and latest_route_stops.naptan_id = called_stations.naptan_id
    where called_stations.naptan_id is null
),

ordered_stops as (
    select
        latest_route_stops.line_id,
        latest_route_stops.direction,
        latest_route_stops.naptan_id,
        lag(latest_route_stops.naptan_id) over (
            partition by
                latest_route_stops.poll_id,
                latest_route_stops.request_path,
                latest_route_stops.route_ordinal
            order by latest_route_stops.stop_sequence
        ) as previous_naptan_id
    from latest_route_stops
    left join run_through_stations
        on
            latest_route_stops.line_id = run_through_stations.line_id
            and latest_route_stops.naptan_id = run_through_stations.naptan_id
    where run_through_stations.naptan_id is null
),

adjacent_pairs as (
    -- Branches share stations, so the same pair can come from several routes.
    select distinct
        line_id,
        direction,
        previous_naptan_id as from_naptan_id,
        naptan_id as to_naptan_id
    from ordered_stops
    where
        previous_naptan_id is not null
        and previous_naptan_id <> naptan_id
),

linked_passes as (
    select
        passes.line_id,
        passes.direction,
        passes.vehicle_id,
        passes.naptan_id,
        passes.pass_time
    from {{ ref('int_station_vehicle_passes') }} as passes
    inner join {{ ref('seed_vehicle_id_lines') }} as linked
        on
            passes.line_id = linked.line_id
            and linked.link_by_vehicle_id
    left join run_through_stations
        on
            passes.line_id = run_through_stations.line_id
            and passes.naptan_id = run_through_stations.naptan_id
    where run_through_stations.naptan_id is null
),

consecutive_passes as (
    select
        line_id,
        direction,
        vehicle_id,
        naptan_id,
        pass_time,
        lag(naptan_id) over vehicle_passes as previous_naptan_id,
        lag(direction) over vehicle_passes as previous_direction,
        lag(pass_time) over vehicle_passes as previous_pass_time
    from linked_passes
    window vehicle_passes as (
        partition by line_id, vehicle_id
        order by pass_time, direction, naptan_id
    )
),

runs as (
    select
        consecutive_passes.line_id,
        consecutive_passes.direction,
        consecutive_passes.vehicle_id,
        consecutive_passes.previous_naptan_id as from_naptan_id,
        consecutive_passes.naptan_id as to_naptan_id,
        consecutive_passes.previous_pass_time as from_pass_time,
        consecutive_passes.pass_time as to_pass_time,
        timetabled_pairs.timetabled_run_seconds,
        date_diff('second', consecutive_passes.previous_pass_time, consecutive_passes.pass_time)
            as run_seconds
    from consecutive_passes
    inner join adjacent_pairs
        on
            consecutive_passes.line_id = adjacent_pairs.line_id
            and consecutive_passes.direction = adjacent_pairs.direction
            and consecutive_passes.previous_naptan_id = adjacent_pairs.from_naptan_id
            and consecutive_passes.naptan_id = adjacent_pairs.to_naptan_id
    left join timetabled_pairs
        on
            consecutive_passes.line_id = timetabled_pairs.line_id
            and consecutive_passes.previous_naptan_id = timetabled_pairs.from_naptan_id
            and consecutive_passes.naptan_id = timetabled_pairs.to_naptan_id
    where consecutive_passes.previous_direction = consecutive_passes.direction
)

select
    {{ row_key(['line_id', 'vehicle_id', 'from_naptan_id', 'to_naptan_id', 'from_pass_time']) }}
        as segment_run_key,
    line_id,
    direction,
    vehicle_id,
    from_naptan_id,
    to_naptan_id,
    from_pass_time,
    to_pass_time,
    run_seconds,
    timetabled_run_seconds,
    cast({{ london_local('from_pass_time') }} as date) as london_date
from runs
where run_seconds > 0 and run_seconds <= {{ var('segment_max_run_seconds') }}
