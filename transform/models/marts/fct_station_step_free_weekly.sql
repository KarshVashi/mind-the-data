{{ config(materialized='table', tags=['station']) }}

-- Step-free outage hours per ISO week (London) and station, for the station
-- files (D73). One row per row of fct_station_disruption_weekly (every
-- dim_station station each week, plus any other station disrupted that
-- week), with rpt_step_free_weekly's figures where the station has a row.
--
-- step_free_status, in order:
--   outage_seen: a step-free outage was listed in at least one observed
--     slot of the week. Hours are a lower bound (D73).
--   none_seen: none was listed, and at least
--     `step_free_min_observed_share` of the week's slots were observed.
--     This says no outage was listed; it does not say the station has
--     step-free access, which no collected data records.
--   not_observed: none was listed, but too little of the week was observed
--     to say so. Every figure is null: missing data is never read as
--     working lifts.
-- The share is the one rpt_step_free_weekly uses to call a week unobserved
-- for repeat_offender. repeat_offender is that model's, so it is null for a
-- station that has never had an outage seen as well as before four weeks of
-- feed.

with spine as (
    select
        week_start,
        iso_week,
        naptan_id,
        observed_share
    from {{ ref('fct_station_disruption_weekly') }}
),

joined as (
    select
        spine.week_start,
        spine.iso_week,
        spine.naptan_id,
        spine.observed_share,
        step_free.outage_hours_seen,
        step_free.planned_hours_seen,
        step_free.unplanned_hours_seen,
        step_free.missing_hours_inside,
        step_free.episodes,
        step_free.episodes_started,
        step_free.repeat_offender,
        case
            when coalesce(step_free.outage_hours_seen, 0) > 0 then 'outage_seen'
            when spine.observed_share >= {{ var('step_free_min_observed_share') }}
                then 'none_seen'
            else 'not_observed'
        end as step_free_status
    from spine
    left join {{ ref('rpt_step_free_weekly') }} as step_free
        on
            spine.naptan_id = step_free.naptan_id
            and spine.week_start = step_free.week_start
)

select
    {{ row_key(['naptan_id', 'week_start']) }} as station_step_free_weekly_key,
    week_start,
    iso_week,
    naptan_id,
    step_free_status,
    if(step_free_status <> 'not_observed', coalesce(outage_hours_seen, 0e0))
        as outage_hours_seen,
    if(step_free_status <> 'not_observed', coalesce(planned_hours_seen, 0e0))
        as planned_hours_seen,
    if(step_free_status <> 'not_observed', coalesce(unplanned_hours_seen, 0e0))
        as unplanned_hours_seen,
    if(step_free_status <> 'not_observed', coalesce(missing_hours_inside, 0e0))
        as missing_hours_inside,
    if(step_free_status <> 'not_observed', coalesce(episodes, 0)) as episodes,
    if(step_free_status <> 'not_observed', coalesce(episodes_started, 0)) as episodes_started,
    repeat_offender,
    observed_share
from joined
