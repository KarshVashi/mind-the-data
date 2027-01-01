# ADR-022: A small public service to check whether a trip was late

Date: 2026-12-25
Status: accepted (owner, 2026-12-26)

## Context

A passenger who wants to know whether a Tube trip in the last four weeks was late has nowhere to look. TfL refunds a trip delayed by 15 minutes or more for reasons within its control if it is claimed within 28 days, but the passenger has to know the trip was that late before claiming. TfL's API gives the status now, not the past, and the trackers that keep history save each line's status every 10 to 15 minutes. They cannot say how long a trip between two stations took.

This project already can. `int_station_vehicle_passes` records when each followed train passed each station (the expected arrival at its last sighting on the boards, so to about a minute), and `int_status_intervals` holds what TfL said and when. A question such as "Stratford to Oxford Circus, 08:20 on 10 December" can be answered from those two tables: when the next train that made the trip arrived, and how that compares with the same trip at the same time on similar days.

Two earlier lines stand in the way:

- The plan's non-goals (PLAN section 1) rule out "a live API or real-time dashboard": the website reads static JSON regenerated weekly.
- The draft ADR-018 says nothing may add server state, accounts or a second platform.

Both held because every published answer could be written out in advance. This one cannot sensibly be. Any two stations on a line, at any minute of 28 days, is a very large set of answers, nearly all of which would never be asked for.

**Is it worth it?** Before deciding, a count is run on prod for four trips on the Central and Victoria lines, asked every 5 minutes from 07:00 to 21:55 over the last 28 days (strike days left out), comparing each with the usual time for that slot. The bar is: at least two of the four trips 15 or more minutes late on 3 or more separate days. The count is rougher than D81: it treats London time as UTC (right until 28 March 2027), puts Saturdays and Sundays together, and compares within the same 28 days. Its `no_train_within_90_min` column also counts closures and missing data, so it is not counted as late.

Result, run on 25 December 2026 over 27 November to 24 December (query `b3b4714e-e1d9-485a-bc09-c22234a2b559`, 102.4 MB scanned):

| Trip | Times asked | No train within 90 min | 15+ min late | Days with a late trip | Worst, minutes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Oxford Circus to Stratford | 4,860 | 188 | 19 | 6 | 52.6 |
| Stratford to Oxford Circus | 4,860 | 190 | 18 | 4 | 62.0 |
| Victoria to Walthamstow Central | 4,860 | 461 | 1,138 | 24 | 153.0 |
| Walthamstow Central to Victoria | 4,860 | 583 | 1,048 | 24 | 153.6 |

**Go**, on the Central line alone: both of its trips were 15 minutes late on 3 or more separate days, which meets the bar. Late answers are rare (under 0.4% of the times asked), so the page will mostly say "not late", but the days it says "late" are real candidates.

The Victoria rows do not measure lateness. Walthamstow Central is a terminus. A train that ends its run there carries no direction on the boards, so it is never given a pass there (D65), and in dev that station has passes in one direction only. A train starting there sits on the board before it leaves, so its pass time is not a departure time. Nearly every Victoria answer was therefore built from a later train or a later lap. So the first version is the Central line, and a terminus at either end of a trip is not supported (D81).

## Decision

Build a small read-only service that answers one question: how long a trip took, how long it usually takes at that time, and what TfL said at the time.

```
prod tables --(daily, GitHub Actions)--> Postgres (Neon) <--(read only)-- FastAPI (Render) <-- passenger
```

1. **The collector and the weekly publish do not depend on it.** The load is the last step of `transform-daily.yml`. If it fails, it leaves a warning and the build stays green. If the database or the page is down, nothing else notices.
2. **The public service has no AWS access.** It reads one small database with a read-only user and nothing else. A separate user that can write is used only by the daily load.
3. **dbt stays the only place that works out when a train passed a station.** The service never infers a pass. It joins loaded passes and takes a median, as D81 defines, in SQL tested on a real Postgres with hand-computed cases: a normal trip, a suspension, a turn-back, a vehicle id that comes round again, a collection gap, both clock changes and a strike day.
4. **"Not known" is a normal answer.** A gap in collection, too few days to compare, or a day not yet loaded is said plainly. Missing data is never shown as on time or as late.
5. **No personal data.** No accounts, no cookies, no stored questions, and the service does not log IP addresses itself. The hosting platforms may keep their own request logs, which are outside its control. The rate limits added later (D82, 2027-01-01) keep to this: each client address is hashed with a key that is random per process, the hashes live only in memory for a few minutes, and the log records only which header the address came from.
6. **It never says a refund is owed.** It does not submit claims, name a cause, or say whether a delay was within TfL's control. It quotes what TfL said. Naming the cause waits until D74's rules have a measured accuracy.
7. **The code is kept apart.** It lives in a top-level `late/` package with its own dependency group, so a change to it never redeploys the collector.

The meaning of each answer (took, usual, longer than usual, and the four verdicts) is D81.

**First version:** the Central line, from the count above, between two stations that are not termini. Both keep a vehicle id with the train. Trips between two stations on that line, with no change. Other lines follow as the data allows: Bakerloo, Jubilee, Northern, Piccadilly, Metropolitan. Not the District, DLR or Waterloo & City, whose trains cannot be followed, and not the Circle or Hammersmith & City until D52 is solved.

**Hosting:** Neon's free Postgres plan and Render's free web service, served at its own subdomain of the site. As read on their pricing pages on 24 and 25 December 2026, and still so at signup on 25 December: neither needs a card, so going over a limit pauses the service rather than sending a bill, and Render's service sleeps after 15 quiet minutes and takes about a minute to wake. A flood of questions on a free plan therefore pauses the service, which is acceptable.

**Load:** the last step of `transform-daily.yml` reads one line and one London day of passes, status intervals and collection gaps from prod, so the extra Athena scan is small. Each day is one transaction, which deletes the day, inserts it again and records the run in `load_run`. After the last day, a transaction of its own drops days older than 56 (D81's comparison window). Running it twice gives the same rows. The writing user's connection string is a repository secret, read only by that step. It cannot be a GitHub environment secret: a job that names an environment gets an environment OIDC subject, which the transform role refuses (`infra/modules/ci_role/main.tf`). The loader also reads the strike and service-hours seeds from the checkout, so the service holds the same calendar as dbt. A trial on Postgres 16 with a made-up month of one line (943,152 passes) took 112 MB with its index, so 56 days of one line is about 225 MB. Thirteen days of Central line dev data, loaded since, agree: 181 bytes a pass with its index and about 23,000 passes on a full day, or about 230 MB for 56 days. The first real load, 38 days, came to about 147 MB, in line with that. Measure again once it holds the full 56 days, before a second line is added.

**Requests:** the line and stations must be on a known list, the time within the last 28 days and not in the future, and every query has a 2-second limit.

**Removal rule:** if either free plan ends, or upkeep takes more than an hour a month, switch the service off and keep the code.

## Alternatives considered

- **A file for every station pair and day, published like the rest of the site.** It would cost nothing and need no server. Not taken because of the number of answers described above. It is the fallback if hosting becomes a burden: precompute the common pairs at a coarser time step and drop the rest.
- **AWS Lambda behind a function URL.** The deploy role denies public functions (`NoPublicFunctions` in `infra/modules/ci_role/main.tf`), because a public function in the account could expose the role that reads the TfL key. Loosening that beside a live collector is not worth it.
- **RDS.** It would cost more each month than the whole project does now.
- **Render's own free Postgres.** It is deleted after about a month.
- **A machine at home.** It holds private data and should not be open to the internet.

## Consequences

- PLAN section 1's "no live API" non-goal is amended: one read-only lookup service is allowed, under the rules above. Everything else the site publishes stays static.
- **Exception to the rule that London-time logic lives only in dbt.** The service turns the passenger's London time into UTC, matches the same London clock time on other days, and sorts days into weekday, Saturday and Sunday, with the IANA `Europe/London` zone and gov.uk's England and Wales bank holidays, kept with the service. dbt still supplies `london_date` with every pass, and the service reads the same service-hours and strike seeds dbt does. Both clock changes are covered by tests.
- The draft ADR-018's "no second platform" line no longer holds for the project as a whole. If ADR-018 is revived, it should say that it adds no platform of its own, rather than that none may be added.
- The project gains two outside accounts, two database users and one DNS record, all set up by the owner. A runbook section covers loading a missed day, switching the page off and changing a password.
- The free plans sleep when idle. The first question after a quiet spell can take about a minute while the service and database wake.
- Before launch (owner, 2026-12-26): the refund wording on the page is checked against TfL's current Conditions of Carriage, and weekend questions can be answered, which needs six loaded days of each kind.
- Before it is linked from the website, its answers are checked against TfL's own incident reports (owner, 2026-12-26, in place of the 10-trip check first planned here, since the owner has too few remembered Central line trips): a Yes must point at a reported incident, and ordinary times must not give one. The first run is in [the data-quality page](../data-quality/2026-12-26-late-trip-checker.md): 114 Yes answers, all during reported disruption, none at 235 answered ordinary times. That shows the verdicts line up with real incidents; it does not show that took is right to the minute, so the page says times are estimates to about a minute. Only the totals go in the repo.
- Revisit after the first month live: database size, wake time, and whether anyone uses it.
