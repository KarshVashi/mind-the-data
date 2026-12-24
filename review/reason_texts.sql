-- The distinct disrupted status texts, for the review desk (D80).
-- Read-only, from prod through the dev workgroup: `make review-fetch`.
-- The text is normalised as int_status_causes does, without the space it adds
-- at each end; a missing reason is empty and not reviewed.

with texts as (
    select
        line_id,
        london_date,
        lower(trim(regexp_replace(replace(coalesce(reason, ''), '|', ' '), '\s+', ' ')))
            as reason_text
    from mind_the_data_prod.int_line_minute_status
    where is_scored and status_severity <> 10
)

select
    reason_text,
    array_join(array_sort(array_agg(distinct line_id)), ' ') as line_ids,
    count(*) as minutes,
    min(london_date) as first_seen,
    max(london_date) as last_seen
from texts
where reason_text <> ''
group by reason_text
order by minutes desc, reason_text asc
