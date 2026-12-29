-- Every line, and the cause TfL named.
--
-- One row per train at a station cost about 190 bytes with its key, so the
-- Central line's 56 days took about 220 MB and the Tube lines together would
-- not fit Neon's free 0.5 GB. A station's London day of trains is now one row:
-- two arrays in step, the seconds after the day's start and the vehicle at
-- each. The lookup reads a few of these rows and joins trains in Python.

create table line (
    line_id text primary key,
    line_name text not null,
    mode_name text not null,
    -- TfL refunds delays of this many minutes or more on the line's mode;
    -- null where the checker does not know the rule.
    refund_minutes integer check (refund_minutes > 0)
);

create table station_day (
    line_id text not null,
    direction text not null check (direction in ('inbound', 'outbound')),
    station_id text not null,
    london_date date not null,
    -- The UTC moment of the London day's midnight: seconds count from here.
    day_start timestamptz not null,
    seconds integer [] not null,
    vehicles text [] not null,
    primary key (line_id, station_id, direction, london_date),
    check (cardinality(seconds) = cardinality(vehicles))
);

-- The cause the reason names (D74's rule), set by the load; null when there
-- is no reason text.
alter table status add column cause text;

drop table pass;

-- Every day is loaded again into station_day by the next run.
delete from load_run;
