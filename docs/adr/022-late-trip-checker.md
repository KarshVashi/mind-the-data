# ADR-022: A small public service to check whether a trip was late

Date: 2026-12-25
Status: proposed

## Context

A passenger who wants to know whether a Tube trip in the last four weeks was late has nowhere to look. TfL refunds a trip delayed by 15 minutes or more for reasons within its control if it is claimed within 28 days, but the passenger has to know the trip was that late before claiming. TfL's API gives the status now, not the past, and the trackers that keep history save each line's status every 10 to 15 minutes. They cannot say how long a trip between two stations took.

This project already can. `int_station_vehicle_passes` records when each followed train passed each station, and `int_status_intervals` holds what TfL said and when. A question such as "Stratford to Oxford Circus, 08:20 on 10 December" can be answered from those two tables: when the next train that made the trip arrived, and how that compares with the same trip at the same time on similar days.

Two earlier lines stand in the way:

- The plan's non-goals (PLAN section 1) rule out "a live API or real-time dashboard": the website reads static JSON regenerated weekly.
- The draft ADR-018 says nothing may add server state, accounts or a second platform.

Both held because every published answer could be written out in advance. This one cannot sensibly be. Any two stations on a line, at any minute of 28 days, is a very large set of answers, nearly all of which would never be asked for.

**Is it worth it?** Before deciding, a count was run on prod for four trips on the Central and Victoria lines, asked every 5 minutes from 07:00 to 21:55 over the last 28 days (strike days left out), comparing each with the usual time for that slot. The bar was: at least two of the four trips 15 or more minutes late on 3 or more separate days.

> Result: _to be filled in from the count before this record is accepted._

## Decision

Build a small read-only service that answers one question: how long a trip took, how long it usually takes at that time, and what TfL said at the time.

```
prod tables --(daily, GitHub Actions)--> Postgres (Neon) <--(read only)-- FastAPI (Render) <-- passenger
```

1. **The collector and the weekly publish do not depend on it.** The load is the last step of `transform-daily.yml`. If it fails, it leaves a warning and the build stays green. If the database or the page is down, nothing else notices.
2. **The public service has no AWS access.** It reads one small database with a read-only user and nothing else. A separate user that can write is used only by the daily load.
3. **dbt stays the only place that works out when a train passed a station.** The service looks up and subtracts. It never infers.
4. **"Not known" is a normal answer.** A gap in collection, too few days to compare, or a day not yet loaded is said plainly. Missing data is never shown as on time or as late.
5. **No personal data.** No accounts, no cookies, no stored questions, and no IP addresses in the service's own logs.
6. **It never says a refund is owed.** It does not submit claims, name a cause, or say whether a delay was within TfL's control. It quotes what TfL said. Naming the cause waits until D74's rules have a measured accuracy.
7. **The code is kept apart.** It lives in a top-level `late/` package with its own dependency group, so a change to it never redeploys the collector.

The meaning of each answer (took, usual, longer than usual, and the four verdicts) is D81.

**First version:** one line, Victoria or Central, whichever did better in the count above. Both keep a vehicle id with the train. Trips between two stations on that line, with no change. Other lines follow as the data allows: Bakerloo, Jubilee, Northern, Piccadilly, Metropolitan. Not the District, DLR or Waterloo & City, whose trains cannot be followed, and not the Circle or Hammersmith & City until D52 is solved.

**Hosting:** Neon's free Postgres plan and Render's free web service, with no card on file, so going over a limit pauses the service and sends no bill. It is served at its own subdomain of the site. The daily load reads one line and one London day at a time, so the extra Athena scan is small.

**Removal rule:** if either free plan ends, or upkeep takes more than an hour a month, switch the service off and keep the code.

## Alternatives considered

- **A file for every station pair and day, published like the rest of the site.** It would cost nothing and need no server. Not taken because of the number of answers described above. It is the fallback if hosting becomes a burden: precompute the common pairs at a coarser time step and drop the rest.
- **AWS Lambda behind a function URL.** The deploy role denies public functions (`NoPublicFunctions` in `infra/modules/ci_role/main.tf`), because a public function in the account could expose the role that reads the TfL key. Loosening that beside a live collector is not worth it.
- **RDS.** It would cost more each month than the whole project does now.
- **Render's own free Postgres.** It is deleted after about a month.
- **A machine at home.** It holds private data and should not be open to the internet.

## Consequences

- PLAN section 1's "no live API" non-goal is amended: one read-only lookup service is allowed, under the rules above. Everything else the site publishes stays static.
- The draft ADR-018's "no second platform" line no longer holds for the project as a whole. If ADR-018 is revived, it should say that it adds no platform of its own, rather than that none may be added.
- The project gains two outside accounts, two database users and one DNS record, all set up by the owner. A runbook section covers loading a missed day, switching the page off and changing a password.
- The free plans sleep when idle. The first question after a quiet spell can take about a minute while the service and database wake.
- The refund wording on the page must be checked against TfL's current Conditions of Carriage before launch.
- Before it is linked from the website, the answers are compared with at least 10 of the owner's own trips. If fewer than 7 of the 10 are within 5 minutes, it does not launch until the reason is found. Only the totals go in the repo.
- Revisit after the first month live: database size, wake time, and whether anyone uses it.
