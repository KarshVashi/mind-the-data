# Status

Updated: 2027-01-01. Every PR updates this page. Decisions waiting on the owner are in [DECISIONS.md](DECISIONS.md): D1, D67, D69, D70, D74, D75 and D82 are open.

## Where things stand

- The collector has run since 2026-11-04. Since the M8 deploy it also polls `Line/{id}/Arrivals` for every line each minute.
- Weekly publishing is live: H12 is done and `PUBLISH_ENABLED` is set. `publish-weekly` has run every Monday through 28 December (week 52), and the site shows week 52 again (see below).
- `OPEN_DATA_ENABLED` is not set, so no monthly open data has gone out. The first run (November) waits on that variable.
- `STATIONS_PUBLISH_ENABLED` is set: W48 station files were published on 2026-12-03 at 01:44 UTC (509 stations, 338 measured).
- **The daily build is green again.** `transform-daily` failed on 30 November and 1 December on `assert_measurement_station_weekdays_have_a_schedule`; the timetable weekday carry-forward (D79, #71) fixed it, and the prod rebuild on 3 December passed with no errors. Week 48 was republished on 3 December with measured figures, station, step-free and journey files.
- November cost: 5.88 USD with VAT (4.90 before) against the 6.50 USD budget, above the plan's estimate. See [cost.md](cost.md).

## Milestones

| Milestone | State | Notes |
| --- | --- | --- |
| M0 Foundations | Done | |
| M1 Collector live | Done | Polling since 2026-11-04; poller reserved concurrency shipped with M3 (#27, ADR-006). |
| M2 Raw catalog, week-one review | In progress | Staging verified on real data. Early review in [2026-11-08-week-one.md](data-quality/2026-11-08-week-one.md). Left: the full-week re-run on fixed staging and `dbt source freshness` in the record. |
| M3 Disruption Index | Done | Merged in #27 on 2026-11-08. |
| M4 Experienced Reliability | Built; gate passes under ADR-014 | #28. 87.1% of judged core-station Tube hours in band on 9 to 13 November against 80% ([fidelity gate](data-quality/2026-11-14-fidelity-gate.md)). Circle and Hammersmith & City are withheld (D52). The corroborated Honesty Gap and planned works came in #46. |
| M5 Publish pipeline | Done, live | R2 upload, Pages deploy hook and `publish-weekly.yml` merged (#30); H12 done; weekly publishing on. |
| M6 League mechanics | Done | #32: Wooden Spoon, Line of the Week, Monday Morning Index, Engineering Works, divisions, season, Recovery Time, strikes-excluded league, sensitivity. Divisions are seeded from W47. |
| M7 Hardening and docs | Done except one item | Docs, Iceberg maintenance, open dataset code, runbook merged. The November cost report is in [cost.md](cost.md) (this PR). Open data waits on `OPEN_DATA_ENABLED`. |
| M8 Every station | Built; acceptance not yet met | Collection live since 2026-11-17 (#43). W48 collection evidence is in [2026-12-02-every-station-w48.md](data-quality/2026-12-02-every-station-w48.md). Pending: the station-level gate share and the dry-run station files, which need the prod rebuild after the daily-build fix and #66. |

## Merged since 15 November

| PR | What |
| --- | --- |
| #34, #35, #36 | Settled decisions, divisions test, public-readiness tidy |
| #40, #42, #41 | Stale dbt tmp tables, portrait card overflow, H12 runbook |
| #43 | M8: arrivals at every station, station views |
| #44 | Count trains on the boards without termini; fill missing directions (D65, D66) |
| #45, #58 | Single-weekday timetables; TfL's Daily schedule mapped to weekdays |
| #46 | Corroborated Honesty Gap, planned works, station termini, weekday timetables  |
| #56 | v2 data uses: step-free outages, disruption causes, countdown drift, run times, contracts, board dropouts (D71 to D75) |
| #64 | Ops: load the schema version without jsonschema |
| #68 | Lint the monthly divisions loop past one month |
| #71 | Daily build fix: timetable weekday carry-forward (D79) |
| #66 | Station, journey and step-free files behind flags |
| #94 | Late-trip checker decision and the go/no-go count (ADR-022 and D81, merged as proposed) |
| #95 | Late-trip checker: store, daily load, API, page and image; live at late.karshvashi.com since 25 December |
| #96 | Late-trip checker go-live fixes: lookups in about 0.2 s, tests on Postgres 18, a notice before the first load |
| #97 | Late-trip checker page: the answer leads with Yes or No, figures and bars, colour by verdict |
| #98 | Late-trip checker: style sheet named by its content, TfL's status text trimmed |
| #104 | Late-trip checker: Christmas and New Year answer not known (D81 amended) |
| #105 | Late-trip checker: six lines loaded in a smaller store, status cut by reason, refund outlook built but off (ADR-023, proposed); live since 2027-01-01 |
| #107 | Late-trip checker: Bakerloo, Jubilee, Northern and Victoria shown beside the Central (ADR-023); live since 2027-01-01 |
| #108 | Late-trip checker: rate limits per client and for everyone, and a cap on database connections (D82); live since 2027-01-01 |
| #38, #39, #59, #65 | Dependency bumps |

## Open PRs

| PR | State | What |
| --- | --- | --- |
| #53 | Draft | Collect lifts, live busyness, BikePoint and status ahead (ADR-019) |
| #54 | Draft | Passenger-weighted league and critical links from TfL demand data (D78) |
| #55 | Draft | Should I Run, journey windows from history and live boards (D76) |
| #89 to #93 | Draft, paused | Review desk for disruption causes; paused by the owner |
| #109 | Open | Late-trip checker: a read-only MCP server at `/mcp` and the JSON API documented (ADR-024, proposed) |

## Blockers and pending

- **The site is current again (fixed 28 December).** From 8 December the website's weekly refresh could not open its pull request, so karshvashi.com stayed on week 48. The owner allowed GitHub Actions to create pull requests there on 27 December; the website then accepted the band reason `implausible_run_time` (journey schema 0.11.0, 7 December) and vendored weeks 51 and 52. Its refresh now runs every Tuesday at 06:00 UTC, the morning after `publish-weekly`.
- **Daily build** (above). Until it is fixed and prod is rebuilt, treat the tables built after 29 November as unverified.
- **M8 acceptance:** the one full ISO week of network-wide data is W48 (23 to 29 November); poll completeness and latency pass (see the data-quality page). The W48 station gate result is recorded in the data-quality page (338 of 509 stations measured) and the station files are published.
- **Industrial action seed:** `rmt-tube-2026-11-26` is recorded as `held`. The RMT suspended the 17-18 and 19-20 December and 4-5 and 6-7 January strikes (Personnel Today, 16 December); those rows are now `called_off`. The next build and publish restate week 51's strikes-excluded table with those days back in (D39); share cards already posted are not redrawn.
- **Poller throttle on 30 November:** one invocation was throttled. The infra deploy smoke test of run 46514719201 (21:15 UTC) hit `TooManyRequestsException` on invoking the poller and retried; this is the likely source.
- **Cost:** November is above the plan's estimate. Whether to act is the owner's call.
- **D1 / ADR-006:** open until the Lambda concurrency quota is granted.

## Owner steps outstanding

1. Set `OPEN_DATA_ENABLED` when you want the monthly open data to go out (runbook, "Monthly open data"); the November run is waiting.
2. Decide on D67, D69, D70, D74, D75 and D1 (DECISIONS.md).
3. After the daily-build fix merges, check that `transform-daily` is green and the prod rebuild has run.
4. The late-trip checker was set up on 25 December (Neon, Render, both database users, the repository secret and `late.karshvashi.com`). The first load ran the same day: 38 days, 17 November to 24 December, about 147 MB. ADR-022 and D81 were accepted on 2026-12-26. The check before launch, against TfL's own incident reports, is in [data-quality/2026-12-26-late-trip-checker.md](data-quality/2026-12-26-late-trip-checker.md): every Yes came during a reported incident. The refund note was checked on 26 December: TfL refunds Tube delays of 15 minutes or more within its control, claimed within 28 days, and excludes strikes, security alerts, bad weather, customer incidents and planned works. TfL's Tube delay page now redirects to its general refunds page, which the note links. Weekend questions get answers from the run on 27 December (Saturdays) and 28 December (Sundays); check one of each before announcing the page, planned for 29 December. Links to the page now carry a share preview: a 1200 by 630 picture, and for a Yes or No answer, the verdict as the description.
5. The every-line store (#105, ADR-023) went live on 2027-01-01: `transform-daily` applied migration `0002_every_line` at 19:42 UTC and loaded all six lines, 45 days each (17 November to 31 December), and the new image was deployed at 20:32 UTC. The page could not answer for about 50 minutes in between. #107 followed the same evening, so the page answers for the Central, Bakerloo, Jubilee, Northern and Victoria lines. Still to decide: the refund outlook part of ADR-023 (it stays off until then), and whether D74 reads "leaf fall" as weather, which bears on the Piccadilly.
6. The rate limits (#108, D82) went live on 2027-01-01 at about 23:14 UTC: a burst from one address got 30 answers, then 429 with `Retry-After`, while `/live` and the style sheet stayed open. Still to do: open the page once and check that its line in Render's log has `"client_source": "cf-connecting-ip"` (runbook, "Rate limits and abuse"); if it says `peer`, set `LATE_LIMITS=0` until that is fixed. Then decide on D82.
7. Decide on ADR-024 (#109): the MCP server at `/mcp` is on once #109 deploys, and `LATE_MCP=0` on Render turns it off without a new build. After the deploy, run the runbook's check ("The MCP server and the JSON API").

## Upcoming dated checks

| Date | Check |
| --- | --- |
| After the daily-build fix | `transform-daily` green on `main`; then republish week 48 so the league file's `open_decisions` drops D68 |
| 2026-12-07 | W49 complete: second week of network-wide data, first week-on-week station comparison |
| 2027-02-17 to 26 | Next announced strike days in the seed (17 to 18, 23 to 24 and 25 to 26 February) |
