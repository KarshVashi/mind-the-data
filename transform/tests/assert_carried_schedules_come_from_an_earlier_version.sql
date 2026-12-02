-- D79: a carried timetable row is an earlier version's schedule pinned to
-- one weekday of a later version. It must name a weekday, belong to a
-- version that has a valid_from (the first version has nothing earlier),
-- come from a TfL timetable, and point at a strictly earlier version. A
-- row that is not carried names no source version. A row carried from a
-- timetable's first version has a null carried_from_valid_from, so its
-- order is not checked here; the unit tests cover the source choice.
select
    line_id,
    naptan_id,
    direction,
    day_type,
    iso_day_of_week,
    service_hour,
    valid_from,
    is_carried_forward,
    carried_from_valid_from
from {{ ref('int_scheduled_headways') }}
where
    (
        is_carried_forward
        and (
            iso_day_of_week is null
            or valid_from is null
            or schedule_source != 'timetable'
            or carried_from_valid_from >= valid_from
        )
    )
    or (not is_carried_forward and carried_from_valid_from is not null)
