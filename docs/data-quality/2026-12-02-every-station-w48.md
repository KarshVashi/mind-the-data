# Every station, ISO week 2026-W48: collection evidence (M8)

Week: Monday 23 to Sunday 29 November 2026 (London is on GMT, so UTC and London dates match). Written 2026-12-02.

Poll completeness and latency pass. The station-level gate result and the station files were added on 2026-12-03, after the W48 station publish; the M8 acceptance check is judged in `docs/PLAN.md`.

## Poll completeness and latency: measured

Read-only Athena query against `mind_the_data_raw.line_arrivals`, partitions `dt` 2026-11-23 to 2026-11-29, run on 2026-12-02 through the dev workgroup (3.8 GB scanned). It reproduces the 2026-12-01 measurement.

| Check | Result | M8 target |
| --- | --- | --- |
| Polls (distinct `poll_id`) | 10,082 over 10,080 minutes | |
| Requests (one per line per poll) | 201,640 over 20 request paths, 10,082 each | |
| Failed requests (non-2xx or recorded error) | 32 | |
| Worst request path, share of requests that succeeded | 99.96% | at least 90% |
| Slowest request | 30,851 ms | |
| Requests over the 45 s budget | 0 | none |

There are two more polls than minutes in the week. Every path has 10,082 requests, so no path lost a poll; why two minutes carry a second poll is not investigated here.

Method: a poll is one collector run (`poll_id`); a request is one row, one line's Arrivals call. A request succeeded when `http_status` is 200 to 299 and `error` is empty. Latency is `latency_ms` as the collector recorded it.

## Station-level quality gate: measured

Read from the published W48 station files (`stations/*.json`, contract 0.10.0, generated 2026-12-03 01:32 UTC, git 44ee808), which carry the status of `fct_station_weekly_measured`. Prod Athena was not queried for this.

| Count | Result |
| --- | --- |
| Stations | 509 |
| Measured (at least one line-direction measured) | 338 |
| Withheld | 155 |
| Not measured | 16 |
| Line-direction rows, 2026-W48: measured | 694 |
| Line-direction rows, 2026-W48: withheld | 368 |
| Line-direction rows, 2026-W48: not measured | 125 |

The 493 line-direction rows that are not measured, by reason:

| Reason | Rows |
| --- | --- |
| `line_not_measured` | 182 |
| `shared_section_misfiled` | 128 |
| `gate_failed` | 100 |
| `terminus` | 58 |
| `gate_not_judged` | 18 |
| `too_few_measured_hours` | 7 |

## Station files: published

`STATIONS_PUBLISH_ENABLED` was switched on and W48 was published on 2026-12-03 at 01:44 UTC. The counts above are from those files. A separate `dry_run` publish was not made.

## Cost

November's total is 5.88 USD with VAT against the 6.50 USD budget; see [cost.md](../cost.md). The M8 acceptance asks for the monthly cost to stay within the H5 budget: it did for November, above the plan's estimate. December, the first month with a full month of every-station collection and station models, is not yet measured.

## What is left for acceptance

1. Fix the daily build and rebuild prod: done, W48 published on 2026-12-03.
2. Gate share for W48: reported above.
3. Station files: published for W48 with `STATIONS_PUBLISH_ENABLED` on.
