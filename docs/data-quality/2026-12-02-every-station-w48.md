# Every station, ISO week 2026-W48: collection evidence (M8)

Week: Monday 23 to Sunday 29 November 2026 (London is on GMT, so UTC and London dates match). Written 2026-12-02.

**M8 acceptance is not met yet.** Two of its checks are measured here and pass. The station-level gate share and the `dry_run` station files are pending.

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

## Station-level quality gate: PENDING

The share of stations that pass the gate for W48 is not reported here. It needs the prod build of the station models after the daily-build fix (a failing `assert_measurement_station_weekdays_have_a_schedule` stopped `transform-daily` on 30 November and 1 December) and #66. Until then there is no number to quote, and none is implied.

## Dry-run station files: PENDING

No `dry_run` publish has produced station files for every station, so the check "valid station files for every station, and stations without enough data say so" has not been run. Station files stay behind `STATIONS_PUBLISH_ENABLED`, which is not set. It depends on the same rebuild and on #66.

## Cost

November's total is 5.88 USD with VAT against the 6.50 USD budget; see [cost.md](../cost.md). The M8 acceptance asks for the monthly cost to stay within the H5 budget: it did for November, above the plan's estimate. December, the first month with a full month of every-station collection and station models, is not yet measured.

## What is left for acceptance

1. Fix the daily build and rebuild prod; `make check` and `dbt build --target prod` green.
2. Report the share of stations passing the gate for W48 here.
3. Run `publish-weekly` with `dry_run=true` after #66 and check the station files.
