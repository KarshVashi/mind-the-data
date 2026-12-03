-- The station-level quality gate for one week (PLAN M8 acceptance): how many
-- stations the station files would show as measured, withheld or not
-- measured, and why. Run before STATIONS_PUBLISH_ENABLED is switched on,
-- for the first full every-station week (2026-W48, 23 to 29 November).
-- Compile with `dbt compile --select station_gate_week --target prod
-- --vars '{preview_week_start: "2026-11-23"}'` and run the SQL in
-- target/compiled, or against dev once dev has been built for the week.
-- Without the var it reads the latest week that has ended.

with station_rows as (
    select
        naptan_id,
        measured_status,
        coalesce(measured_withheld_reason, measured_status) as reason
    from {{ ref('fct_station_weekly_measured') }} as weekly
    where weekly.week_start = (
        {% if var('preview_week_start') %}
            select date '{{ var("preview_week_start") }}'
        {% else %}
            -- Without the var: the latest week that has ended.
            select max(ended.week_start)
            from {{ ref('fct_station_weekly_measured') }} as ended
            where ended.week_start <= date_add('day', -7, current_date)
        {% endif %}
    )
),

stations as (
    select
        naptan_id,
        case
            when count_if(measured_status = 'measured') > 0 then 'measured'
            when count_if(measured_status = 'withheld') > 0 then 'withheld'
            else 'not_measured'
        end as station_status
    from station_rows
    group by naptan_id
)

select
    'station' as grain,
    station_status as gate_status,
    count(*) as n_rows,
    count(*) * 1e0 / sum(count(*)) over () as row_share
from stations
group by station_status
union all
select
    'line_direction_row' as grain,
    measured_status || ': ' || reason as gate_status,
    count(*) as n_rows,
    count(*) * 1e0 / sum(count(*)) over () as row_share
from station_rows
group by measured_status || ': ' || reason
order by grain asc, n_rows desc
