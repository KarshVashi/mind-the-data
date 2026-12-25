-- The late-trip checker's store (ADR-022, D81). Times are UTC (timestamptz);
-- a london_date is dbt's London date of the row. The daily load owns every
-- table: it replaces a line's stations and hours, and a London day's passes,
-- gaps and status, each in one transaction.

-- A line's stations, from dim_station and dim_line_station_role.
create table station (
    line_id text not null,
    station_id text not null,
    station_name text not null,
    is_terminus boolean not null,
    -- Order along the line, for lists only: first appearance walking the
    -- line's ordered routes.
    line_order integer not null,
    primary key (line_id, station_id)
);

-- The line's ordered routes from its latest route sequences: B can be
-- reached from A in a direction when one of its routes lists A before B.
create table route_stop (
    line_id text not null,
    direction text not null check (direction in ('inbound', 'outbound')),
    route_ordinal integer not null,
    stop_sequence integer not null,
    station_id text not null,
    primary key (line_id, direction, route_ordinal, stop_sequence)
);

-- Scheduled hours from transform/seeds/line_operating_hours.csv, minutes
-- from London midnight; an end past 1440 runs into the next day.
create table service_hours (
    line_id text not null,
    day_type text not null check (day_type in ('mon_thu', 'fri', 'sat', 'sun')),
    start_minute integer not null,
    end_minute integer not null,
    primary key (line_id, day_type),
    check (end_minute > start_minute)
);

-- One row per train at a station, from int_station_vehicle_passes. The
-- lookup reads one station and direction over a time range, so the key
-- leads with those columns and is also the lookup's index.
create table pass (
    line_id text not null,
    direction text not null check (direction in ('inbound', 'outbound')),
    station_id text not null,
    pass_time timestamptz not null,
    vehicle_id text not null,
    london_date date not null,
    primary key (line_id, direction, station_id, pass_time, vehicle_id)
);

-- What TfL said, from int_status_intervals. A run that spans midnight is
-- kept once, under its start.
create table status (
    line_id text not null,
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    is_missing boolean not null,
    severity_description text,
    reason text,
    is_planned boolean,
    primary key (line_id, starts_at),
    check (ends_at > starts_at)
);

-- Stretches with no successful arrivals poll for the line (D81), clipped to
-- their London day. Anything that overlaps one is not_known.
create table poll_gap (
    line_id text not null,
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    london_date date not null,
    primary key (line_id, starts_at),
    check (ends_at > starts_at)
);

-- One row per line and London day loaded. A day with no row has not been
-- loaded, and a question about it is not_known. status_intervals counts the
-- status runs that overlap the day, so a run across midnight counts on both.
create table load_run (
    line_id text not null,
    london_date date not null,
    day_kind text not null check (day_kind in ('weekday', 'saturday', 'sunday')),
    is_strike boolean not null,
    passes integer not null,
    status_intervals integer not null,
    poll_gaps integer not null,
    loaded_at timestamptz not null default now(),
    source_commit text not null,
    primary key (line_id, london_date)
);
