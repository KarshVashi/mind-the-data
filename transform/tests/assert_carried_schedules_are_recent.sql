{{ config(severity='warn') }}

-- D79: a current timetable version still running on a weekday schedule
-- carried from a fetch more than 14 days before it. The reference job
-- fetches each stop about weekly, so this is a second partial fetch in a
-- row: TfL may have changed the timetable since, and the carried schedule
-- is drifting from it. It warns rather than fails; the weekday is still
-- measured against the last schedule TfL gave for it. Measured on the
-- source's fetch time, which a first version (null valid_from) also has.
select distinct
    line_id,
    naptan_id,
    direction,
    day_type,
    iso_day_of_week,
    valid_from,
    carried_from_valid_from,
    cast(timetable_fetched_at as date) as source_fetched_date
from {{ ref('int_scheduled_headways') }}
where
    is_carried_forward
    and valid_to is null
    and date_diff('day', cast(timetable_fetched_at as date), valid_from) > 14
