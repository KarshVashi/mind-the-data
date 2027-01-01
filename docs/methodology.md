# Methodology

How the Tube League Table turns Transport for London's live data into a weekly ranking of London rail lines, what each number means, and where the numbers are weak.

The table ranks every line two ways:

- **Declared view, the Disruption Index:** what TfL's own status feed said about the line, minute by minute, weighted by severity and time of day.
- **Measured view, Experienced Reliability:** how long passengers actually waited, inferred from the arrival boards at a fixed set of stations, against the timetable.

The gap between the two, hours in which TfL said Good Service while the boards showed a long gap, is the **Honesty Gap**.

**Status, methodology v0.3.** Both views are built and run daily, and the weekly files carry both. On 14 November 2026 the owner settled: the Disruption Index is a time-weighted mean severity on a 0 to 800 scale (D19); a line is ranked only if it ran at least half its scheduled hours (D22); publishing goes ahead while other definitions are open, with provisional labels (D36); the quality gate tests the inference against the trains on the boards (ADR-014, D46) and fails the run when it fails, skipping only the measured tables, so the declared league always builds (D44, D55); the measured view is **published** for each line-week whose own gate passes (D42); and the weekly highlights (D47 to D50). Public publishing starts once the Cloudflare setup is done. On 15 November 2026 the owner accepted the remaining readings below, so `open_decisions` in the published files is empty. On 18 November 2026 the owner also accepted D65 (filling a missing prediction direction) and D66 (trains run without termini). Each is tagged with its decision number (`D16`) from [DECISIONS.md](DECISIONS.md) or its record (`ADR-004`) in [adr/](adr/), and the table at the end says which are decided. Every published file lists the open decisions it rests on in `open_decisions`.

---

## 1. Data

### What is collected

A collector polls TfL's Unified API every minute and keeps every response unchanged (ADR-002, ADR-003):

| Feed | Cadence | Used for |
| --- | --- | --- |
| Line status (Tube, Elizabeth line, DLR, Overground, tram) | every minute | the declared view |
| Line disruption | every minute | reason text for incidents |
| Arrivals at about 50 measurement stations | every minute | the measured view |
| Arrivals for every stop, one call per line (from M8, ADR-016) | every minute | station views |
| Stop disruption | every 5 minutes | context |
| Timetables, route sequences, severity codes | weekly (timetables for other stations: a seventh of them each day) | scheduled service, reference |

Collection started on **4 November 2026**. None of it can be backfilled, so the first week (2 to 8 November) is partial.

Failed requests are stored too, with their HTTP status and an empty payload. That is what lets the pipeline tell "no data" from "no disruption".

### Measurement stations

`config/stations.yaml` lists 2 to 5 stations per line (2 only where a line is that short): busy core stations every train calls at, plus stations that see every train for a branch. One Arrivals call returns every line serving a station, so interchanges count for several lines. The choice of each station is justified in that file.

### Time

Everything is stored in UTC. London time is applied only in the transformation, from seeded time bands and day types, so a clock change is handled in one place. A week is an ISO week, Monday 00:00 to Sunday 23:59 London time.

### Missing data is never Good Service

A minute with no successful poll, or a poll that has no entry for the line, is **missing**. Missing minutes leave both the numerator and the denominator of every score. They are never read as Good Service, and never as a delay.

**Completeness** is the share of a line's scheduled minutes that were observed. It sits beside every score. A line-week under 90% completeness is marked **provisional**: it is still ranked, with the flag and the reason shown (D20).

---

## 2. Declared view: the Disruption Index

### The status of a minute

For each line and each London minute inside its scheduled service hours (D17), the pipeline takes the latest successful poll in that minute that lists the line, and every status entry in it whose validity period covers the minute (ADR-013, D23). When several statuses apply at once, **the highest severity weight wins**; ties go to the lowest TfL code. A planned closure never hides an unplanned delay on top of it (ADR-004).

### Severity weights

From `transform/seeds/severity_weights.csv`:

| TfL status | Weight |
| --- | --- |
| Good Service | 0 |
| Minor Delays | 1 |
| Special Service | 1 |
| Reduced Service | 1.5 |
| Severe Delays | 3 |
| Part Suspended | 5 |
| Suspended | 8 |
| Bus Service | 5 unplanned, 0 planned |
| Planned Closure, Part Closure | excluded (engineering works) |
| Service Closed | excluded (D16) |

An unknown status code fails a test and stops the build. It is never given a default weight.

**Planned works under a suspension or delay code (D69, pending).** TfL sometimes labels planned engineering works Suspended, Part Suspended or Severe Delays instead of Planned Closure or Part Closure. Such an entry counts as a closure, with weight 0, when either:

- TfL files its disruption as planned work (category `PlannedWork`); or
- its reason text says so, by a pattern in `transform/seeds/planned_works_reasons.csv` such as "planned engineering work" or "planned closure". "Unplanned" does not match.

The reason is read sentence by sentence, because TfL often reports two events in one message: "No service between Colindale and Edgware while we fix a signal failure at Edgware. … NO SERVICE between Battersea Power Station/Morden and Charing Cross/Euston via Bank due to planned engineering works. GOOD SERVICE on the rest of the line." The reason-text rule applies only when at least one sentence says planned works and every sentence that reports a disruption ("no service", "no Piccadilly line service", "no trains", "not stopping", "fewer trains", "suspended", "delays", "closed", "reduced service", "part closure", "rail replacement") says planned works too. "Good service on the rest of the line" and "Tickets will be accepted …" report no disruption. A message that mixes works with an incident therefore keeps its full weight: the incident is real, and one status entry cannot be split between the two. A sentence ends at every full stop not followed by a digit, since TfL also runs sentences together (".Tickets", a full stop then a line break) and writes times as "08.15". An abbreviation such as "St. " would break a sentence in two; that leaves a disruption sentence without its works wording, which keeps the weight rather than removing it.

An **overrun** always counts, and an overrun match always wins over both planned-works signals: if the reason says the works overran, the entry keeps its full weight, whether TfL files it as planned or not. Works that run late are a reliability failure, and a missed overrun would hide one, so the list is generous. It matches "overrun", "overrunning", "over-running", "over running", "overran", "late finish", "finish/finishes/finished/finishing late", "taking longer than expected/planned", "later than expected/planned", "not (yet) (been) completed/finished", "not (yet) complete", "will/would not be completed/finished" and "taking longer to complete/finish". The patterns carry no backslashes (the seed loader drops them); word edges are written `(^|[^a-z])` and `([^a-z]|$)`.

Because the works entry weighs 0, any unplanned delay alongside it still wins the minute (ADR-004).

Other planned statuses keep their weight: a planned Reduced Service scores 1.5, and a planned Minor Delays 1.

### Time weights

From `transform/seeds/time_bands.csv`, by the London calendar date and time of the minute (D21):

| When | Weight |
| --- | --- |
| Weekday 07:00 to 10:00 and 16:00 to 19:00 | 2 |
| Other weekday service | 1 |
| Saturday and Sunday, including Night Tube | 0.75 |

Because the band follows the calendar day, Friday's service after midnight counts as Saturday, and Sunday's after midnight counts as Monday off-peak (D21).

### Scored minutes

A minute is **scored** when it is scheduled, observed, and not under a closure or Service Closed. Engineering works are left out of the reliability score and reported separately (PLAN 7.4). A minute counts as engineering works when its winning status is a Planned Closure, a Part Closure, or planned works under a suspension or delay code (D69). Such a minute is in the Engineering Works table, not in the index or Good Service %.

### The index

```
Disruption Index = 100 × Σ (severity weight × time weight) over scored minutes
                       ÷ Σ (time weight) over the same minutes
```

That is the time-weighted average severity of the line's scored minutes, times 100, on a scale from **0** (Good Service in every scored minute) to **800** (Suspended in every scored minute). Lower is better. A peak minute counts twice in both the top and the bottom, so a line with more peak service is not favoured by a larger denominator, and a disrupted peak still moves the average twice as much as an off-peak minute (D19, decided 2026-11-14).

Worked example: a weekday with 60 scored peak minutes (weight 2) and 120 off-peak minutes (weight 1), of which 30 peak minutes were Severe Delays (3). Σ (severity × time) = 30 × 3 × 2 = 180; Σ time weight = 60 × 2 + 120 × 1 = 240; index = 100 × 180 / 240 = 75.

### Supporting numbers

- **Good Service %:** the share of scored minutes at Good Service.
- **Incidents per 100 service hours.** An incident starts when a scored minute carries an unplanned status with a weight above 0, and ends when the line goes quiet. Incident minutes fewer than 5 quiet minutes apart merge. Missing minutes neither start nor end an incident. An incident belongs to the day and week it starts in (D18).
- **Median recovery:** minutes from the first to the last incident minute of each closed incident (D18).
- **Typical bad hours** on each line page: up to three London hours of the day with the highest share of disrupted scored minutes over the line's history, each with at least 300 scored minutes (D37).

### Ranking

Lines are ranked by Disruption Index, lowest first. Ties go to the higher Good Service %, and lines still equal share a rank. A line with no scored minutes is unranked (D20).

**Engineering works.** A line is ranked only if it ran at least 50% of its scheduled hours; engineering works took the rest. Otherwise it keeps its index but shows as **"Not ranked: engineering works"** (D22, decided 2026-11-14). Between 25% and 50% under closures, a line is ranked and marked provisional, because it is ranked on what is left of its week (D35). A provisional or unranked line is never named in the card's headline (D38).

### Weekly highlights

- **Wooden Spoon:** the bottom-ranked line of the week. Lines sharing the bottom rank are split by line id, and the file says how many share it (D48).
- **Line of the Week:** the largest fall in Disruption Index since the previous week, among lines ranked and not provisional in both weeks. There is none, with a stated reason, when the previous week has no data, was not complete or was under 90% observed, or when no line improved (D47). The first full week, 9 to 15 November, has none, because the week before began on a Wednesday.
- **Worst incident:** the incident starting in the week with the most severity-weighted minutes, each incident minute counted at its severity weight. Ties go to the longer, then the earlier (D48).
- **Monday Morning Index:** the Disruption Index over Monday 07:00 to 10:00 for each line, ranked the same way (D49).
- **Engineering Works:** hours each line's worst status was a closure, per week, most first (D50).
- **Recovery Time:** each line's median recovery over the week's closed incidents, quickest first; ties go to fewer incidents. **Provisional**: it rests on D18, which is still open, and every published copy says so (D59).

### Divisions

Two divisions of ten lines (D57). They are seeded by Disruption Index over the first **two** complete weeks (9 to 22 November 2026, once the second ends), not the four the plan set, and the seeding is marked **provisional** until four complete weeks exist ([ADR-015](adr/015-divisions-seed-from-two-weeks.md), D56). A complete week is one every line has finished with at least 90% of the network's minutes observed. Until the seeding weeks exist, the month's file says "not yet seeded" and shows no table.

Divisions play from December 2026. Each month, lines are ranked within their division by the month's Disruption Index, with the weekly rules. At the end of the month the bottom three ranked lines of Division One swap with the top three of Division Two. Lines level on index and Good Service % at a promotion or relegation place are split by line id. A line not ranked that month (mostly closed for works, or nothing scored) neither goes up nor down.

A provisional month moves no one (D57, settled 15 November 2026). If any ranked line was observed for under 90% of its scheduled minutes in the month, the whole month is provisional: ranks are shown, every line stays in its division, and the model records `movement_held_reason = provisional_month`. The whole month is held, not just the thin line, so that a thin month cannot relegate a line, and so that dropping one line from the swap cannot pull a better line down in its place.

### Season

The season runs from 1 April to 31 March and resets each April. Its table is the Disruption Index over every date of the season so far, ranked like the weekly table. The 2026-27 season starts with the collector on 4 November 2026, so until April 2027 it is the season to date (D58).

### Strikes

Strikes are kept in the main table: they are part of what passengers get. The industrial action seed lists 2026 action on the lines in scope, each row with its public source. Each week's file also carries a **strikes-excluded** table. It leaves out, for each line, the whole London dates of action that was held or announced for it (a noon-to-noon strike removes both days), and ranks the rest of the week the same way. In a week with no action it is identical to the main table, and a test checks that on every build (D60).

### Sensitivity

The weights are a judgment, so each published week is re-ranked under three alternative weight sets (PLAN 7.5, D61):

- every minute weighing 1;
- severity weights 1 to 5 by order instead of 1 to 8;
- peaks weighing 3 and weekends 0.5.

`meta/methodology.json` reports, for each week and set:

- Spearman's rank correlation with the published ranks;
- the largest change of rank;
- whether the top three or bottom three lines change.

On the first published week (4 to 8 November, collected from a Wednesday, so about 70% observed) the correlations were 0.98 to 0.99. No line moved more than two places, and the top three did not change.

### What TfL says goes wrong (D74, not published)

For every disrupted minute, the cause named in TfL's own status text. It is **the cause as named by TfL, not the root cause**: the text is written for passengers, it names one cause at a time, and a station or line name in it is not a cause.

- **Which minutes.** Scored minutes whose worst status is not Good Service, as in the index. Missing minutes, engineering-works minutes and Service Closed minutes are left out, so a minute with no data is never counted as anything.
- **The rule: the cause named first.** The reason is lower-cased with its whitespace folded. Each cause has a pattern in the seed `disruption_cause_patterns`. Of the causes whose pattern matches, the one whose match starts earliest in the text wins; a tie goes to the lower priority number. So "a signal failure at Stamford Brook and train cancellations" is a signal failure, and "faulty train at Richmond and train cancellations" a faulty train, whatever the order of the list. A text that matches nothing is **No cause given**, as is a missing one.
- **Causes.** 19: train cancellations, signal failures, points failures, faulty trains, track faults, customer incidents and illness, people, animals or objects on the track, staff unavailable, fire alerts and fires, power and electrical faults, road and bridge incidents, engineering works and overruns, flooding and weather, emergency services and security alerts, planned service changes (a reduced service "will operate", a train "will not run"), platform screen door faults, track inspections, late running, and congestion from other lines. A word stem such as "fire" matches after a word boundary, so "firefighters" counts as fire.
- **The table.** `rpt_disruption_causes_weekly` has, per ISO week, a row per line and cause, and one per cause for the network (`line_id` = `network`): minutes, the share of the scope's disrupted minutes, the share of its suspended minutes (Suspended and Part Suspended; null when there were none) and severity-weighted minutes. Time weights are not applied.
- **Reading it.** Shares of minutes are not shares of incidents: a long suspension outweighs many short delays. Several causes in one text count once, for the first. TfL can name a cause late or not at all, so a share is a share of what TfL says.

---

## 3. Measured view: Experienced Reliability

**Published since 14 November 2026 (D42),** line-week by line-week. A line's measured numbers appear only when its own week passes the gate (see "What is published for a line-week" below); otherwise the file says why, in `measured_withheld_reason`, and the site shows the reason rather than a number. Experienced Reliability ranks the lines by excess wait. The Disruption Index still leads the card while the measured ranking builds a history; PLAN 7.3 has the measured rank lead once validated.

### Inferring arrivals

TfL does not publish when trains actually arrived. Each Arrivals board shows predictions, polled every minute, and an arrival is inferred from how a train's predictions end. The rules, with a Python reference implementation (`src/mind_the_data/analysis/arrivals.py`) that the SQL model is tested against row for row:

1. **A board** is one platform and direction at a station (D28). TfL lists some predictions with no direction. A prediction with no direction takes one of two:
   - on lines that link by vehicle id, the direction the same train's other sightings on that platform list that day;
   - otherwise the platform's direction, when of its predictions that day that list a direction at least 95% list the same one, except at a stop where some of the line's trains end their trip.

   A train terminating at the station, or listed on "Platform Unknown", is never given one. Any other prediction with no direction is left out (D65).
2. **Duplicates.** Within one board in one poll, a prediction within 15 s of the one before it is the same train listed twice, and is dropped (D25).
3. **Linking sightings across polls.** Predictions in consecutive successful polls are the same train when they are each other's nearest match and their expected arrivals are within 45 s. A train standing at the platform links by a separate rule. On lines whose vehicle ids are stable, sightings link by vehicle id instead; that is the Victoria line and, since 15 November 2026, Bakerloo, Central, Circle, Hammersmith & City, Jubilee, Metropolitan, Northern and Piccadilly (D26, D27). District is left out because its ids are not stable (78.5% followed from Victoria to Earl's Court).
4. **Arrival.** A train has arrived when its last sighting was at most 120 s from the platform and the next successful poll no longer shows it, or when it shows 0 s at the last poll. Time to go is computed from the poll time, not TfL's `time_to_station`, which counts from an older timestamp (D40).
5. **Arrival time** is the last expected arrival seen. Two arrivals on one board within 45 s are one train that dropped off the board for a poll (D26).
6. **Phantoms**, trains seen once and never within 120 s, are discarded.
7. **A failed poll** neither confirms nor denies an arrival (D28).

### The timetable

Scheduled headways come from TfL's weekly timetables for each measurement station and direction, with platforms pooled because timetables have none (D29). Every listed departure counts, including two in the same minute (D31). Each day uses the latest timetable fetched by then (D32).

A schedule TfL names for one weekday ("Tuesdays") applies on that weekday only. Where a timetable also has a generic schedule ("Monday - Thursday"), the weekday's own schedule is used on its day and the generic one on the others, so no day counts two schedules' trains (D67, pending).

If a newly fetched timetable has schedules for a day type but leaves one of its weekdays with none (on 30 November 2026 TfL renamed some weekday schedules "Mondays", leaving Tuesday to Thursday blank), that weekday keeps the schedule of the most recent earlier timetable that covered it until a fetch covers it again. Those rows are flagged as carried forward. A weekday no earlier timetable covers is never given a schedule: it is reported as a gap (D79).

TfL returns no timetable for the Elizabeth line or the Overground, so those lines use estimated frequencies per station, hour band and day type (`seed_line_frequencies`, flagged `is_fallback`). Where two estimates disagreed, the lower frequency was used, so service is never judged against a busier timetable than the real one (D33).

### Headways and excess wait

A **headway** is the time between consecutive inferred arrivals at one station and direction, platforms pooled (D29). It belongs to the London hour of the arrival that ends it, the train a waiting passenger boards (D30). A headway that spans a collection gap, or an hour without scheduled service, is dropped rather than read as a long gap (D28, D42).

For each station-direction-hour, assuming passengers arrive at random:

```
actual average wait    = Σ h² / (2 × Σ h)   over observed headways h
scheduled average wait = Σ H² / (2 × Σ H)   over scheduled headways H
excess wait            = actual − scheduled   (minutes; negative values kept)
```

A negative excess wait means the line ran better than its timetable, and is shown as such.

The weekly **excess wait** for a line is the mean over its gated hours that have at least one headway (D42).

### Long gaps

A **long gap** is a headway more than twice the longest scheduled gap in that hour (D34). Using the longest rather than the mean scheduled gap flags fewer gaps: a gap counts only when no scheduled gap that hour comes near it. Long gaps are reported per 100 gated station-direction-hours (D42).

### Quality gate

An hour of inferred arrivals is only trusted when the inference agrees with what the boards showed (ADR-014, accepted, D46). For each line, station, direction and London hour (D42):

- the hour must be **observed**: at least 54 successful polls at the station, no gap over 150 s between polls, and a single UTC hour (the repeated hour at the October clock change is left out);
- trains **on the boards** are counted by vehicle id: each visit of an id to the station and direction that came within 120 s of it, plus inferred arrivals whose train had no id. An hour with no train on the boards and none inferred is not judged; one with inferred trains but none on the boards fails;
- inferred trains must be **between 80% and 120%** of the trains on the boards.

The plan first compared inferred trains with the timetable. The boards list only about 85% of timetabled trains, while the inference finds almost exactly the trains the boards list, so that band failed hours where the inference was right ([gate recheck](data-quality/2026-11-12-gate-recheck.md)). The band's width is kept: at 5 trains an hour, ±20% is one train.

Hours outside the band are excluded from excess wait, long gaps and the Honesty Gap.

**Current result.** On 9 to 13 November 87.1% of judged core-station hours on measured Tube lines were in band, against a target of 80% ([data-quality/2026-11-14-fidelity-gate.md](data-quality/2026-11-14-fidelity-gate.md)); under the old band the same hours scored 65.4%. Failing hours are almost all above 120%: on lines that do not link by vehicle id, a train held short of the platform can count once per poll (D26, D27). The gate test now fails the build when more than 30% of the last seven days' judged core-station hours are out of band, or when no hour was judged at all (D44). dbt then skips the measured tables only. The declared league, divisions and season are built from status data that does not use the inference, so they are rebuilt as usual (D55, ADR-014). Any week the measured tables had not finished at their last good build has its measured numbers withheld (`measured_not_rebuilt`) until the gate passes again; nothing measured is ever shown from a partial week.

### What is published for a line-week

The build-wide gate says the inference works; each line-week must also pass on its own before its numbers are published. In order, the measured numbers are withheld when:

| Reason | Rule | Decision |
| --- | --- | --- |
| `line_not_measured` | the line is one of the four not measured | D43 |
| `shared_section_misfiled` | Circle or Hammersmith & City (below) | D52 |
| `no_measured_hours` | no hour passed the gate | D42 |
| `gate_not_judged` | no judged hour at a core or branch station (Liberty has only termini) | D51 |
| `gate_failed` | more than 30% of the line's judged hours at core and branch stations are out of band, the build-wide limit applied to the line | D51 |
| `too_few_measured_hours` | under half its scheduled station-direction-hours measured | D42 |

Termini are left out of the line's gate because their boards over-count arrivals (D33); their hours still drop out of the numbers one by one when they fail. A custom window, such as a Wednesday-to-Tuesday post, sums the daily figures over its dates and applies the same rules to the sums, so a line can pass over the window and fail on one day.

The Elizabeth line and the Overground are measured against estimated frequencies, not TfL timetables (D33). A line-week with any measured hour on those estimates is published with `is_weak_evidence: true` and is **not ranked** on Experienced Reliability (D53): estimates were set to the lower of two sources, so their scheduled waits are long and their excess wait reads low. A trains-run share above 100% on these lines is the sign of that.

### Trains run against the timetable

Trains on the boards divided by scheduled trains, over observed station-direction-hours at core and branch stations (D66). Termini are left out, as in the gate: at some, TfL lists departing trains with no direction, so they never count, and at others it lists arriving trains on more than one platform. In W46 (9 to 15 November), with D65 and D66, it ran across the published Tube lines from 0.74 (District) to 0.92 (Bakerloo). Before D66 the Metropolitan read 0.68, mostly because Uxbridge and Amersham showed almost no departures. The boards may leave trains out, so this is a lower bound on what ran, not a count of cancellations. On the shared section of the Circle and Hammersmith & City lines the boards file every westbound train under Hammersmith & City, so both lines' figures are withheld until trains there can be assigned by vehicle-id history (ADR-014).

### Lines not measured

Four lines are marked `not_measured`, with no measured numbers or rank: the DLR (no vehicle ids, predictions rounded to the minute), the tram (closures and directions with no timetable), Waterloo & City (both its stations are termini) and the Suffragette line (closed at both its stations during the review) (D43). Tube termini in the direction trains end, and three tram station-directions TfL returns no timetable for, are unscheduled and so unmeasured (D33).

### Circle and Hammersmith & City

Every westbound train at Baker Street, King's Cross and Liverpool Street is listed as Hammersmith & City, Circle trains included. The Hammersmith & City line's westbound headways there are therefore about halved, which makes its excess wait read low and hides its long gaps, while the Circle has no westbound trains at those stations at all. Until trains are split by vehicle-id history (the ADR-014 follow-up), **neither line's measured view is published** (D52). Their declared numbers are unaffected.

### The Honesty Gap

An hour counts towards the Honesty Gap when all three hold (D68, settled 3 December 2026):

1. **Good Service for the whole hour.** The line's worst declared status was Good Service in every minute of the London hour, with no missing minute.
2. **Long gaps at two or more stations, in the same direction.** At least two of the line's core and branch measurement stations (not termini), in the same direction, each had a gated hour (one that passed the quality gate) with a long gap ending in that hour.
3. **Good Service over each gap.** For each of those gaps, the declared status was Good Service in every minute it spans, from the minute of the train before to the minute of the train that ends it, with no missing minute.

It is reported as hours per week and as a share of the line's Good Service hours with at least one gated measurement. That denominator is unchanged (D42).

The terms are exact:

- **Long gap:** over twice the longest scheduled gap of the hour it ends in (D34).
- **Same hour:** both gaps end in the same London calendar hour. A gap belongs to the hour of the train that ends it (D30).
- **Same direction:** the direction the boards give the trains, inbound or outbound, filled where missing (D65).
- **Branches:** not told apart. The status covers the whole line, so a station on each branch can corroborate.
- **Stations:** the line's core and branch measurement stations. Termini are left out of the two-station count, as they are from trains run (D66) and the gate (D51): at a terminus one train can be listed on two platforms, which would read as two boards agreeing, the artefact this rule filters out. Their gaps still count as long gaps and their hours stay in the denominator. This was decided on 19 November, before the 18 to 24 November data was examined. Station views (M8) are not used.
- **Lines that cannot be corroborated:** Lioness and Windrush have one core measurement station each, and Liberty has none, so no hour of theirs can have two. Their Honesty Gap is published as null with the reason `honesty_gap_not_corroborable`, not as 0, which would read as TfL always being right. Their Good Service hours with a measurement are still shown. Missing evidence is never counted as Good Service.

**Why two stations.** When one board drops a train, a long gap appears at that station only. When the service has a real gap, it shows at more than one station. Requiring two separate boards rules out the first case. On 9 to 15 November (W46), the main Tube lines read 26% (Bakerloo) to 72% (Piccadilly) under this rule, against 48% to 85% under the earlier one-station rule. Requiring Good Service over the whole gap changed almost nothing: a whole Good Service hour nearly always covers the gap too. The counts, built in dev on 20 November with termini left out, are in D68.

**Fixed in advance.** This rule was fixed on 19 November 2026, before any Honesty Gap figure for 18 to 24 November had been computed, so that week's result could not shape it.

**A known risk.** The boards list about 85% of timetabled trains, and whether the rest ran is not known (ADR-014). Two-station corroboration removes gaps caused by one board dropping a train, but not by a train missing from every board. The District is the case to watch. On 17 November, every-station data (M8) showed that 27 of its 45 long gaps contained a train dropped by one board. On other lines, 0 or 1 did. Its vehicle ids are also unstable (D27). The dropout check is repeated for 18 to 24 November. It is reported beside the Honesty Gap, but it is not part of the rule. The figures are published as measured, with this caveat beside them, until the boards can be checked against an independent count.

### Station views (M8)

From M8 the same method is applied at every station, not only the 50 measurement stations (ADR-016). Station views sit beside the line scores and never feed them: the line scores keep reading the 50-station feed.

- **Source.** `Line/{id}/Arrivals` for every line each minute, which lists predictions for every stop on the line.
- **Per station, line and direction**, each ISO week:
  - trains seen on the boards and trains per hour
  - the median gap between trains
  - long gaps per 100 hours, by the same long-gap rule as lines
  - where TfL publishes a timetable: scheduled trains, the share of them on the boards, and excess wait
- **Observed hours.** An hour counts when the line's feed has at least 54 successful polls in it and no collection gap touches it.
- **Gate.** Each hour is judged on the same 80% to 120% band as lines (ADR-014). A station-direction is published as measured only when at least 70% of its judged hours are in band and it was measured for at least half its hours of service. Otherwise it is not measured, with the reason: no observed hours, gate not judged, gate failed, or too few measured hours.
- **Withheld lines.** Lines withheld at line level (Circle and Hammersmith & City, and lines not measured) are withheld at every station on them.
- **Ends of the line.** A station that is the first or last stop of any of a line's routes (every terminus and the end of every branch) is withheld on that line, with the reason `terminus` (D70). At these stops TfL lists departing trains with no direction (Uxbridge, Amersham, Wimbledon) or lists an arriving train on two platforms (Stratford, Richmond), so trains seen, the share of the timetable, gaps and excess wait would be wrong. The scheduled trains and the observed hours are still shown. The same station on another line, where it is not an end, is measured on its own. A stop where only some trains turn back, and no route ends, is not withheld; its figures can read low because trains that end their trip there are not given a direction.
- **No timetable.** TfL returns no timetable for Elizabeth line and Overground stations. They get observed figures only, and the timetable-based ones are left empty.
- **Station disruption.** Closures, lift and step-free outages, and other disruptions come from the network-wide stop disruption feed, counted in 5-minute slots. Standing information notices are left out. A missing poll lowers the observed share and is never read as no disruption, so the hours are a lower bound.

Station figures start provisional: one full week for a first snapshot, four for trends.

#### Step-free access (D73, settled 2 December 2026)

How often a station was seen with step-free access out (a lift, ramp or step-free route), from the same feed.

- **Classifier.** TfL puts "No Step Free Access -" on notices that are not about step-free access (an escalator fault, a signal failure, minor delays, a station closed for staff). The headline is removed, and the body has to say that step-free access, a lift or a ramp is not available or out of service. Closures keep their own category, and standing notices are left out.
- **Checked by hand on 20 November 2026.** There are 377 distinct (type, text) strings in the feed since 4 November that are not standing notices or closures. The old keyword match took 330 of them; 11 were not step-free outages (2 escalator faults, 1 platform equipment fault, 2 staff-shortage closures and 1 signal failure and 1 delays notice under the headline; a lift fault that makes a station exit-only; 2 crowd-control exit-only notices and 1 footbridge notice that say step-free access is still available). Precision was 319 / 330 = 96.7%. The new rule keeps the 319 and drops the 11. Every distinct text the old match took in 9 to 15 November was read in full, and no false positive was found among the ones the new rule keeps. Recall: the 47 strings the keyword match missed were screened for ramp, level access, wheelchair, accessible, lift and escalator words, and none reports a step-free outage (23 are escalator faults). A wording that names neither step-free access, lifts nor ramps would still be missed. In the week of 9 November the old match gave 3,529 station-hours and 88 stations, the new one 3,299 and 85. The published station disruption table still uses the old match until D73 is answered.
- **Episodes.** The feed has no clear time. An outage is seen in a 5-minute slot when a successful poll lists it. Between two sightings of a station, an observed slot with nothing listed ends the episode; slots with no successful poll are unknown, so the episode continues and that time is counted as missing hours, apart from the hours seen. A gap is never read as fixed or as still broken.
- **A lower bound.** Hours seen start at the first poll that listed the outage and stop at the last, so they under-count by the unknown time before and after, and by every missed slot. An episode starting at the feed's first slot was already broken when collection began.
- **Repeat offender.** True when 3 or more of the last 4 weeks had an outage seen. False only if 3 cannot be reached even if every week with fewer than half its slots observed had one; null otherwise, and until 4 weeks of feed exist.
- **No denominator.** No collected data says which stations have step-free access (route sequences carry no accessibility fields), so this is how often an outage was seen, not availability. Both ids of an interchange (for example Willesden Junction 910G and 940G) carry the same notice, so totals by id count such a station twice.
- **In the station files** (`fct_station_step_free_weekly`, only when `STEP_FREE_PUBLISH_ENABLED` is on): every station and week gets a status. `outage_seen`: an outage was listed in at least one observed slot, with the hours above. `none_seen`: none was listed and at least half the week's slots were observed (`step_free_min_observed_share`, the same share repeat offender uses). It does not say the station is step-free. `not_observed`: none was listed but under half the week was observed, so every figure is null rather than 0. An outage seen in a poorly observed week is still `outage_seen`, as a lower bound. Known limit: a week that falls wholly inside an episode's unobserved gap (no successful poll between two sightings that straddle it) has no sighting, so it reads `none_seen` if the network's share for the week is at least half; the gap's hours are counted in the next sighted week's `missing_hours_inside`.

### Countdown drift (D71, settled 2 December 2026)

Does "2 min" on the board mean two minutes? `int_prediction_errors` and `rpt_prediction_accuracy` score TfL's countdown at 2, 5 and 10 minutes out, per line and London week.

**What it measures.** The "actual" arrival is not an independent observation: it is the inferred arrival (section 3, Inferring arrivals), which is TfL's own last prediction before the train left the board, at about one-minute poll resolution. So this measures **how far TfL's countdown drifts before the end**, not whether trains arrived when the board said by any outside clock. A countdown under 2 minutes is too close to the prediction that sets the arrival time to say anything, and is not scored.

- **Source.** The 50 measurement stations (`int_inferred_arrivals`), which run from 4 November, so the series is consistent from its first week, and whose stations carry a role, so termini can be left out (D66). The every-station feed starts on 17 November and has no station roles on `main` yet.
- **Lines.** Only lines linked by vehicle id (D27): Bakerloo, Central, Circle, Hammersmith & City, Jubilee, Metropolitan, Northern, Piccadilly and Victoria. The District (unstable ids), the DLR (no ids), the Elizabeth line, the Overground, the Tram and the Waterloo & City are left out.
- **Matching.** For each inferred arrival with a vehicle id and a direction, at a core or branch station, and each horizon, the prediction for the same vehicle id on the same board (station request, stop, line, platform and direction) whose countdown at the poll (expected arrival minus poll time, D40) was nearest the horizon, within 30 seconds either side (lower edge in, upper edge out). It must be polled no earlier than the horizon plus 30 minutes before the arrival (so a train up to 30 minutes later than the board said still counts), after the same train's previous arrival on that board, and before the sighting that sets the arrival time, which is never scored against itself. Ties go to the earlier poll. A board with no platform name is matched as one board.
- **Error.** Signed error is the actual time to arrival minus the countdown: positive means the train came later than the board said. Absolute error is its size.
- **Weekly figures.** Arrivals eligible, the share with a matched prediction, the median and 90th percentile of absolute error, the median signed error, the share within 60 seconds, and how many real seconds a countdown minute lasted (60 × total actual ÷ total predicted). Percentiles are nearest-rank, so they are exact and can be checked by hand.
- **Minimum.** A line-week-horizon is shown only with at least 200 matched predictions.
- **Published** in `journey/{iso_week}.json` per line and horizon, only when `JOURNEY_PUBLISH_ENABLED` is on. A horizon under the minimum, or in a week whose arrivals cover fewer than 7 London days (`partial_week`: the collector's first week, a feed outage, a day the line did not run, or measured tables not rebuilt to the week's end), is `not_measured` and its error figures are null; the counts stay.
- **Known biases.** Only trains with an inferred arrival are scored. A train that was withdrawn, reformed or vanished from the board more than 2 minutes out has no arrival, so it is in neither the matched share nor the errors: the figures say nothing about trains that never came. A train more than 30 minutes later than its countdown counts as unmatched. The Circle and Hammersmith & City boards file some trains under the other line (D52); a prediction filed under one line never matches an arrival filed under the other, so that arrival counts as unmatched. Read the two lines together.

### Segment run times (D72, settled 2 December 2026)

From the every-station feed, the time a train takes between two adjacent stations, so the slowest and least predictable stretches of each line can be found.

- **Lines.** Those that link by vehicle id (D27): Bakerloo, Central, Circle, Hammersmith & City, Jubilee, Metropolitan, Northern, Piccadilly and Victoria. The District (unstable ids), DLR (no ids), and the Elizabeth line, Overground and Tram (trip ids, not train ids) are left out for now. The Metropolitan's ids are only partly reliable, so its rows carry a flag.
- **A run** is two consecutive passes of one vehicle at stations that are neighbours in the line's route sequence, in the same direction. A pair is dropped when it skips a station (a pass was missed), when the direction changes (a turnback), or when the passes are more than 15 minutes apart (a layover or a lost id).
- **Stations trains run through are not stops.** TfL's Metropolitan route lists Willesden Green, which its trains pass without stopping. A station counts as run through on a line when a TfL timetable stopping pattern on the line calls at the stations either side of it one after the other and no pattern calls at it; its passes are ignored and the run is between its neighbours (Wembley Park to Finchley Road).
- **Checked against the timetable.** A time band whose median run is more than 2.5 times the slowest run TfL's timetables give for the segment (`segment_max_timetable_ratio`) is `not_measured` (`implausible_run_time`). Only a fault in the feed gets there: in week 48 of 2026, the Piccadilly's boards east of Alperton list each eastbound train under the id of the one in front, and Central trains reversing at Woodford for Hainault are listed inbound as they leave, so both pair a pass with one a train interval later. Every other band was at most 1.65 times the timetable; short segments, timetabled at a minute or two, are the closest to the limit. A segment with no timetable is not checked.
- **Per week, line, direction and segment:** the number of runs, the 10th, 50th and 90th percentile in seconds, and variability as p90 minus p50. A segment needs 30 runs in the week. `paired_share` says how many of the vehicle-id passes at the first station found a next-station pass.
- **Times include one dwell.** A pass is the board's expected arrival at the last sighting, so a run holds a stop at one end, which end depending on how long the board keeps a train listed at the platform.
- **Resolution is about a minute at each end.** The median of a few dozen runs is good to a few seconds, but p10, p90 and variability include the boards' timing noise, most on short segments, so read variability on long segments first.
- **Slowest is mostly distance.** Long outer segments top any list by median; variability on longer segments is the better sign of trouble.
- **By time band, for journeys** (`rpt_segment_run_times_banded`, published in `journey/{iso_week}.json` only when `JOURNEY_PUBLISH_ENABLED` is on). Each run is put in the time band of its departure from the first station (London time, the same bands as the league's time weights: weekday early, AM peak, inter-peak, PM peak, evening, and weekend). Per week, line, direction, segment and band: runs, the nearest-rank median and 90th percentile, and `paired_share`. A band needs 30 runs (`segment_min_runs`); below that it is `not_measured` (`too_few_runs`), and with none `no_runs`, with null times; a band the timetable rules out is `implausible_run_time` (above). A line-week whose runs cover fewer than 7 London days (`segment_min_days_with_runs`) is `partial_week` throughout, so the first every-station week (W47, from 17 November) is never published as measured. Every segment ever run on the line gets a row for every band of every week the line ran, so no segment disappears silently. The Circle and Hammersmith & City are `withheld` (`shared_section_misfiled`, as D52 withholds their measured view): a train filed under the other line is followed onto its stations. Lines not followed by vehicle id are listed with `vehicle_ids_not_followed`. These are run times, not journey times: there is no wait, interchange or walking time in them.

### Board dropouts (exploratory, not published)

Can you trust TfL's boards? A train that shows on the boards at the station before X and at the station after X, in route order, has passed X. If X's boards never showed it, X's boards **dropped** it (D75, pending). This is the companion test D68 reports beside the Honesty Gap; it does not change the Honesty Gap.

- **Source.** Vehicle-id passes at every station (`int_station_vehicle_passes`, M8): a train is "shown" at X when its id came within 2 minutes of X on X's boards. A train's consecutive passes A, X, C along one of the line's routes are shown at X. Consecutive passes A then C, with X the only station between them on the line's routes, are checked against X's own listings for that trip, from 10 minutes before A to 2 minutes after C, in the trip's direction or with none. If X listed the train within 2 minutes of arrival, it was shown; its pass was out of order or had no direction. Otherwise X **dropped** it, either never listing it or losing it before it arrived.
- **Not judged:**
  - lines left out by `seed_board_dropout_lines`: the DLR (no vehicle ids), the Elizabeth line (some trains run through stations and TfL serves no timetable to say which), the Waterloo & City (no station between two others);
  - trains whose run from A to C overlaps a collection gap in the line feed (D28): missing data is never read as a dropout;
  - termini: the first or last stop of any route of the line, or a seeded terminus (D66, D70);
  - stations where a dropout could not be seen, because A and C are next to each other on another branch (Mornington Crescent, between Euston and Camden Town);
  - stations a TfL timetable stopping pattern runs through, read from the timetables' station intervals (the Piccadilly at Turnham Green, the Metropolitan between Wembley Park and Finchley Road). Shown and dropped trains are both left out there, so the share is not biased either way;
  - passes at A and C more than 20 minutes apart: the train may have been held, stabled or reversed.
- **Per station and line, each ISO week:** trains judged, trains dropped and the dropout share. A share needs at least 100 judged trains.
- **Long gaps.** Per line, the share of the measured view's long gaps (scheduled, gated hours, D34) at these stations that contain a train dropped at the same station in the same direction, its pass time taken as halfway between A and C. A share needs at least 20 long gaps. A long gap with a dropout inside it is at least partly the boards' doing, not the service's.
- **Caveats carried per line.** The District's vehicle ids are not stable (D27), so a reused id can join two trains. On the Circle and Hammersmith & City, boards on the shared section file some trains under the other line (D52), which reads as a dropout. The Overground has no timetable, so every train is taken to call at every station.
- **A floor, not a count.** A train missing from two boards in a row is not judged, nor is one missing from every board: that still needs TfL's own train counts (ADR-014, open item 2).

---

## 4. What is published

Every Monday the latest complete week is exported as JSON and two share card images (PLAN 8, [site-integration.md](site-integration.md)):

- `league/{iso_week}.json` and `league/latest.json`: the ranked table, provisional flags and unranked reasons, the week's highlights (Wooden Spoon, Line of the Week, worst incident), the Monday Morning Index, the Engineering Works and Recovery Time tables, the week's industrial action, the strikes-excluded table, and one insight line;
- `lines/{line_id}.json`: each line's weekly history, with unranked reasons and hours under works, and typical bad hours;
- `divisions/{yyyy-mm}.json`: the month's divisions, or the seeding, or "not yet seeded" (D56, D57);
- `season/{season}.json`: the season table to date (D58);
- `meta/methodology.json`: the weights, thresholds and open decisions actually used, from the same seeds as the build, plus the industrial action list with sources and the sensitivity analysis;
- `meta/index.json`: every published week, month, season and line file;
- `stations/index.json` and `stations/{naptan_id}.json` (behind `STATIONS_PUBLISH_ENABLED`): station views, with step-free outages behind `STEP_FREE_PUBLISH_ENABLED` (D73);
- `journey/{iso_week}.json` (behind `JOURNEY_PUBLISH_ENABLED`): segment run times by time band (D72) and countdown drift (D71) per line;
- `cards/{iso_week}.png`: 1200×675 and 1080×1350 share cards.

Every file carries `schema_version`, `generated_at`, `data_window`, `completeness` and `git_sha`, so any number can be traced to the code that made it. Each run rewrites every past week from the current marts, so the archive always shows the current methodology (D39).

The card's insight line names, in order: the lowest trains-run share under 95%; otherwise the lowest Good Service % (D38, D54). The Honesty Gap is left off the card until it is known whether the boards omit trains that ran (ADR-014, open item 2); it stays in the files with its caveat. It never names a provisional line, or a weak-evidence line for a measured headline. Measured fields in each league and line file are `null` with a `measured_withheld_reason` when withheld; `meta/methodology.json` lists the gate thresholds and the withheld lines.

---

## 5. Known limits

- **One-minute resolution.** A disruption shorter than a minute between polls can be missed, and every status is held for the whole minute it was seen.
- **Declared status is TfL's word.** The declared view measures what TfL said, not what ran. That is the point of the measured view.
- **Flat weights for partial suspensions.** A Part Suspended line scores 5 whether one station or half the line is shut. Scaling by the affected section is planned for later.
- **Long closures distort small denominators.** A line under engineering works is scored on the hours left, where delays on top of a part closure count while the Good Service around them does not. Over half its hours closed, it is not ranked (D22); a quarter to a half, it is marked provisional (D35).
- **No passenger weighting.** A minute on the Central line counts the same as a minute on the Waterloo & City.
- **Estimated hours and frequencies.** Seven lines' service hours (D17) and the Elizabeth line and Overground frequencies (D33) are estimates. For those lines the gate compares boards with estimates partly checked against the same boards, so a pass is weak evidence.
- **Held trains.** Without vehicle-id linking, a train held just outside a platform can count once per poll, which shortens headways exactly when there is a delay. This biases the measured view against showing delays (D26). It is most of what the gate now catches.
- **Boards are not a train register.** Trains run is what the boards listed; a train the boards never showed counts as not run.
- **Circle and Hammersmith & City share boards that misfile trains** on the section from Baker Street to Liverpool Street, which distorts both lines' measured numbers there, so neither is published (ADR-014, D52).
- **Platform changes.** A train that switches platform during its approach can count at both (D28).
- **Strikes** are kept in the main table. The strikes-excluded table drops whole days, so a noon-to-noon strike also drops the unaffected half of each day (D60). The seed is maintained by hand from public sources; an announced strike is updated once its date passes.
- **Divisions seeded on two weeks.** One unusual week can put a line in the wrong division for a month; the seeding is marked provisional until four weeks exist (ADR-015).
- **Station views at termini and split interchanges.** The line view leaves termini out of its gate because trains there are counted twice (D33). Station views judge termini on their own hours, so termini often show as not measured. An interchange with both a Tube and a rail id (for example Canada Water) appears as two stations.
- **Disruption categories are a judgement.** They follow TfL's own types plus a keyword match for lifts and step-free access; Part Closure counts as a closure.
- **No external validation yet.** Once three 4-week periods exist, the ranking will be compared with TfL's own share of scheduled trips operated, and the rank correlation reported here.

---

## 6. Decisions behind this methodology

On 15 November 2026 the owner accepted every recommended reading below, so each is **decided**; the one decision still open is D1 / ADR-006 (the poller's reserved concurrency, waiting for a Lambda quota), which changes no published number. The figures keep their provisional labels where the data is thin (D35, D56) and the Recovery Time table keeps its provisional label (D18, D59). Earlier, ADR-004 and ADR-014 were accepted, and D19, D22, D36, D42, D44, D46, D47 to D50 and D55 decided on 14 November 2026. A later change to any reading is a seed or variable edit and a rebuild; past weeks are rebuilt with it (D39).

| Decision | Subject | Affects |
| --- | --- | --- |
| [ADR-004](adr/004-multiple-statuses.md) | Highest weight wins when statuses overlap | declared (accepted) |
| [ADR-013](adr/013-poll-per-line-minute.md), D23 | Which poll and entries describe a minute | declared (decided) |
| D16 | Service Closed is left out of the score | declared (decided) |
| D17 | Scheduled hours; estimates for 7 lines | both (decided) |
| D18 | Incidents and recovery | declared (decided) |
| D19 | Disruption Index: time-weighted mean severity, 0 to 800 | declared (decided) |
| D20 | Ties, unranked and provisional lines | declared (decided) |
| D21 | Time bands follow the London calendar day | declared (decided) |
| D22 | Ranked only if open at least half the scheduled hours | declared (decided) |
| D25 | Duplicate predictions (15 s) | measured (decided) |
| D26, D40 | Linking sightings, arrival rule, time to go | measured (decided) |
| D27 | Vehicle-id linking (Victoria and eight more Tube lines; not District) | measured (decided) |
| D28, D29 | Boards, failed polls, pooled platforms | measured (decided) |
| D30, D31, D32 | Hours of a gap, same-minute departures, timetable versions | measured (decided) |
| D33 | Fallback frequencies (Elizabeth line, Overground) | measured (decided) |
| D34 | Long gap against the longest scheduled gap | measured (decided) |
| D35 | Provisional when 25% or more is closures | declared, publishing (decided) |
| D36 | Publish with provisional labels while decisions are open | publishing (decided) |
| D37 | Typical bad hours | publishing (decided) |
| D38 | The card's insight line | publishing (decided) |
| D39 | Past weeks rewritten each run | publishing (decided) |
| D42 | Gate grain, denominators, Honesty Gap; publish the measured view | measured, publishing (decided) |
| D43 | Lines not measured | measured (decided) |
| D44 | Gate test fails the build | measured (decided) |
| [ADR-014](adr/014-gate-tests-inference-fidelity.md), D46 | Gate tests inference against trains on the boards; trains run reported | measured (decided) |
| D47 | Line of the Week | declared, publishing (decided) |
| D48 | Wooden Spoon and worst incident | declared, publishing (decided) |
| D49 | Monday Morning Index | declared, publishing (decided) |
| D50 | Engineering Works table per week | declared, publishing (decided) |
| D51 | A line-week's own gate decides whether its measured numbers are published | measured, publishing (decided) |
| D52 | Circle and Hammersmith & City measured view withheld | measured, publishing (decided) |
| D53 | Weak-evidence lines shown but not ranked on Experienced Reliability | measured, publishing (decided) |
| D54 | The card's insight leaves out the Honesty Gap for now | measured, publishing (decided) |
| D55 | A failing gate never holds back the declared view | measured (decided) |
| D63 | The open dataset's contents and licence | publishing (decided) |
| D64 | Iceberg maintenance scope (auto-apply) | operations (decided) |
| D65 | A prediction with no direction takes one where the boards show it | measured (decided) |
| D66 | Trains run measured at core and branch stations, not termini | measured, publishing (decided) |
| D67 | A single-weekday timetable schedule applies on that weekday only | measured, stations (pending) |
| D68 | The Honesty Gap counts an hour only when two stations agree | measured |
| D69 | Planned works under a suspension or delay code are engineering works; overruns count | declared (pending) |
| D70 | Station views withhold their measured figures at an end of the line | stations (pending) |
| D71 | Countdown drift: matching, horizons, minimum count | measured, journey file (settled 2026-12-02) |
| D72 | Segment run times: which lines, which pairs, and what a time means | measured, journey file (settled 2026-12-02) |
| D73 | Step-free outage hours are a lower bound, counted from sightings | station views (settled 2026-12-02) |
| D74 | Disruption causes as TfL names them, not root causes (not published) | declared (pending) |
| D75 | Board dropouts: a train seen either side of a station but not at it | station views, not published (pending) |
| D79 | A timetable that drops weekdays keeps the earlier schedule for them | measured, stations (decided) |
| [ADR-022](adr/022-late-trip-checker.md), D81 | Late-trip checker: which trips, what took and usual mean, when it cannot say | late-trip checker (decided 2026-12-26) |
| [ADR-015](adr/015-divisions-seed-from-two-weeks.md), D56 | Divisions seeded from two weeks, provisional | declared, publishing (decided) |
| D57 | Division size, monthly measure, promotion and relegation | declared, publishing (decided) |
| D58 | Season table, April to March | declared, publishing (decided) |
| D59 | Recovery Time table (provisional on D18) | declared, publishing (decided) |
| D60 | Industrial action seed and strikes-excluded table | declared, publishing (decided) |
| D61 | Sensitivity weight sets | declared, publishing (decided) |

The weights for the status codes the plan names, and the time-band weights, are the build plan's values. D16 adds Service Closed to the weights, and D21 decides how the bands map onto calendar days. Sensitivity under three alternative weight sets is reported each week in `meta/methodology.json` (see Sensitivity above, D61).

## Late-trip checker

**Status: accepted on 2026-12-26 (ADR-022, D81).** "Was my train really late?" answers one question about one trip in the last 28 days: took longer than usual by 15 minutes or more, or not. It reads the station passes the station views are built from (M8) and infers nothing of its own. The page answers for the Central, Bakerloo, Jubilee, Northern and Victoria lines. The store loads the Tube lines whose vehicle ids follow a train between stations and whose boards have no known filing problem: those five and the Piccadilly (ADR-023). A line is shown only after its own check against TfL's incident reports, and once its first day is loaded. The four added to the Central passed that check on 2026-12-29 and were shown on 2027-01-01; the Piccadilly stays hidden until its Uxbridge branch is explained. The Metropolitan (ids only partly reliable), Circle and Hammersmith & City (trains filed under each other on the shared section, D52), Elizabeth line and London Overground lines are possible but wait for their own check against TfL's incident reports; the District (unstable ids, D27), DLR (no ids), Waterloo & City (both stations are ends of the line) and trams are left out.

### The answer

- **The trip.** Pick a line, then two stations on it and the time you set off, in London time. The trip must be direct: one of the line's routes lists the first station before the second. Trips that start or end at an end of the line are refused for now, because a train starting there sits on the boards before it leaves, and one finishing there carries no direction, so the boards give no usable time.
- **Took.** From the time you asked to the earliest arrival at the second station by a train that left the first station within 90 minutes of that time and reached the second within 2 hours of leaving, wait included. A train that came back to the first station before arriving started a new trip there, so its earlier pass does not count.
- **Usual.** The middle (median) of the same measure, from the same London clock time, on the other days of the same kind (weekdays, Saturdays or Sundays, with bank holidays counted as Sundays) among the 56 London days before today. A day counts only if a train made the trip, data was collected all the way, it was not a strike day or a Christmas or New Year day (see below), and the clock time happened exactly once that day. At least 5 such days are needed.
- **Late by 15 minutes or more** when took minus usual, rounded down to whole minutes, is 15 or more. The page shows took in whole minutes, rounded down, and usual as took less that difference, so its figures add up to the verdict. The answer leads with a word for the question "15 minutes or more longer than usual?": yes, no, unclear (no train seen) or not known, followed by took, usual and the difference, and bars marking 15 minutes over usual. The page's colour follows the word but never replaces it.
- **What TfL said** at the time is quoted as it was said, and marked where it was not recorded.
- **The same answer everywhere.** The JSON API (`GET /trips`) and the MCP server at `/mcp` (ADR-024) give the same answers as the page, through the same code, with the same refusals.

**Proposed, not yet shown (ADR-023).** The two items below are built but switched off until ADR-023 is accepted; until then a Yes carries D81's refund note instead.

- **The cause.** Each stretch of what TfL said carries the cause its reason names, by D74's rule (the cause whose words come first; "No cause given" when none match). A status run is cut wherever TfL changed its reason, so each stretch has one reason.
- **Refund outlook.** Only for a Yes, a line under the answer reads every reason TfL gave during the trip: **likely** when every named cause is TfL's own equipment, trains or staff (signal, points, train, track or platform-door faults, staff unavailable, track inspections, engineering works that overran, even when TfL filed them as planned, as D69 reads them); **unlikely** when every named cause is someone or something else (customer incidents, people or objects on the track, police and security alerts, weather, road and bridge incidents), when the changes were planned, when a strike was called for the day (whatever the line's refund rule) or TfL's status named one (not a lightning or bridge strike, nor one called off), or when the delay is under the line's refund threshold (15 minutes on the Tube and DLR, 30 on London Overground and the Elizabeth line); **hard to say** otherwise, including a mix, symptoms such as cancellations, a status that showed no problem, and a trip with a stretch where no status was recorded. The list of causes and how they are read is `late/mtd_late/causes.py`; it is this checker's reading, never TfL's decision.

### When it cannot say

The answer is **not known**, never on time, when:

1. the day asked about, or the day 3 hours 30 minutes later, has not been loaded;
2. the time falls in TfL's Christmas or New Year timetable, from 05:00 on 24 December to 05:00 on 27 December, or from 05:00 on 31 December to 05:00 on 2 January, when ordinary days are no guide;
3. the line was not scheduled to run at that time (the scheduled hours of `line_operating_hours`, with the previous day's late running);
4. collection had a gap, two successful polls of the line's boards more than 150 seconds apart, at any point from the time asked to the arrival (or to 3 hours 30 minutes later if no train arrived);
5. fewer than 5 days could be compared.

Otherwise, if no train made the trip, the answer is **no train seen**, which does not prove none ran (see below).

### Limits

- **Times are estimates.** A pass time is TfL's expected arrival at the train's last sighting on the boards, not an observed arrival, so took and usual are good to about a minute.
- **Boards are not a train register.** A train the boards never showed cannot be seen, so "no train seen" can also mean the boards dropped a train that ran (D75).
- **Usual is only as good as the days behind it.** A disruption on several comparison days at the same time raises usual and hides lateness; strike days are left out, other disruptions are not.
- **Bank holidays** count as Sundays for usual, while the scheduled hours follow the weekday (as the line view does, D17).
- **Strike days** get an answer, with a note, and are never used as comparison days (`held`, `announced` and `outcome_unknown` in the industrial action seed, D60).
- **Clock changes.** Times are compared by the London clock. In the hour repeated in October you pick which of the two you meant; a time in the hour skipped in March is refused. A comparison day on which the clock time did not happen exactly once is left out.
- **Not a refund decision.** TfL decides refunds, compares with its own journey times and does not refund delays it says were outside its control. TfL publishes no list of which causes those are, so the outlook reads the cause's name and says it is a reading. TfL's status describes the whole line, and a reason can be about a part of the line the trip did not use. The page links to TfL's refunds page and never says a refund is owed.
- **Privacy.** No accounts or cookies, and questions are not stored. The service logs the route template, the status, the time taken and the verdict of each request, which header gave the client's address (a name such as `cf-connecting-ip`) and whether a limit refused it, never the stations, the time asked about or the address it came from. To rate limit (D82), it keeps a hash of each recent client's address (for IPv6, of its /64) in memory only, with a key that is random each time the service starts, and forgets it once it has been idle for a few minutes. Its host may keep request logs of its own, which the service does not control.

## Licence

The figures this project publishes, the weekly files, share cards, `meta/` files and the monthly open dataset, are offered under **CC BY 4.0** (D63; [LICENSE-DATA](../LICENSE-DATA)). Credit "mind-the-data". The code is MIT ([LICENSE](../LICENSE)). The source data is TfL's and stays under [TfL's transport data terms](https://tfl.gov.uk/corporate/terms-and-conditions/transport-data-service): keep the attribution below wherever the figures or the open dataset are reused.

Powered by TfL Open Data.
