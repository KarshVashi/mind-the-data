# Decisions inbox

Decisions waiting on the owner. Every PR updates this page. When a decision is settled, move it to "Settled" with the date and the outcome.

## Classes

- `auto-apply`: if the owner says nothing by the deadline, the recommended default applies and is recorded under "Settled".
- `never-default`: nothing happens until the owner answers. This covers:
  - security boundaries, IAM or OIDC;
  - money or quotas;
  - metric semantics;
  - deviations from the delivery plan (kept privately, outside this repo);
  - publishing;
  - data deletion.

  For these, the deadline is only a reminder. The item stays pending until it is answered.

## Deadlines

The deadline is 72 hours after the item enters this inbox. Unless a section says otherwise, an item below entered on 2026-11-07, so its deadline was 2026-11-10 12:00 UTC.

## Pending

D1, D67, D69, D70, D74, D75 and D82 are open. D81 was settled by the owner on 2026-12-26, D68 on 2026-12-03, and D71, D72 and D73 on 2026-12-02; their entries stay below with the detail.

### D67. A single-weekday timetable schedule applies on that weekday only

- **Entered:** 2026-11-18. **Deadline:** 2026-11-21 18:00 UTC, as a reminder. **Class:** `never-default` until the dev check below has run on the real schedule combinations. It rests on an assumption about what TfL sends (a single-weekday schedule is a whole day, not a supplement) that no one has yet checked against the data. Once the check confirms it, it can return to `auto-apply`: no published figure moves, since none of these stops is a measurement station and the station views are unpublished. **Recommended:** as implemented, subject to the check. The one choice in it, that a weekday's own schedule beats the generic one, has no other reading that avoids counting trains twice.
- **Context:** from 18 November 2026 TfL sends single-weekday schedules ("Tuesdays", "Wednesdays", "Thursdays") in the timetables of some District and Metropolitan stops, found by the daily reference job (ADR-016). The stops are Barbican, Euston Square, Wembley Park, Rickmansworth and Watford on the Metropolitan, and West Brompton and East Ham on the District. `assert_timetable_schedules_are_mapped` failed, and the transform skipped every model downstream of `stg_timetable`. The 12:06 and 17:05 UTC runs on 18 Nov both failed this way.
- **Why not map them to `mon_thu`:** `int_scheduled_headways` sums every schedule of a day type in a timetable version. A stop with "Tuesdays", "Wednesdays" and "Thursdays" would get three days of trains on each of those days.
- **First fix (18 Nov, superseded):** the names went into an allow-list seed and their departures were dropped, so those stops had no timetable for Monday to Thursday and fell back to the no-timetable rule in the station views.
- **Implemented:** `timetable_schedule_day_types` has a nullable `iso_day_of_week`. A schedule for one weekday (Mondays to Fridays) sets it; a blank means every day of the day type, as before. `int_scheduled_headways` carries the column and keeps single-weekday rows apart, so each weekday gets only its own trains. `int_measured_hours` and `int_station_measured_hours` match a row when `iso_day_of_week` is null or equals the day's weekday (the previous day's, for hours past midnight). The allow-list seed is gone: the mapping test fails on any name not in the day-type seed, as it did before D67, and `assert_one_timetable_schedule_per_day_type` now counts schedules per day type and weekday.
- **Rule when a stop has both kinds:** within one timetable version and day type, a single-weekday schedule wins on its own weekday. The generic schedule ("Monday - Thursday") covers the day type's other weekdays, as one copy for each. A day therefore matches exactly one schedule. A day type with no single-weekday schedule is untouched, so normal stops produce the same rows as before (with a null weekday). A weekday that has no schedule at all (a stop that lists only Tuesdays to Thursdays has none for Monday) has no row, and the station views use their no-timetable rule for that day: hours in which a train was seen, never a gap, never Good Service.
- **Assumption: replacement, not supplement.** A single-weekday schedule is taken as that weekday's full timetable, replacing the generic one, not as extra trains on top of it. If TfL in fact sent "Tuesdays" as a supplement (a handful of extra or altered journeys, with the rest of Tuesday's service still in "Monday - Thursday"), the rule would drop the generic trains on Tuesday: the stop would show a few trains and very long scheduled gaps that day, every observed train would look like a surplus, and "trains run" would read far above 100%. Two things guard it:
  - `assert_measurement_station_weekdays_have_a_schedule` (error) and `assert_station_weekdays_have_a_schedule` (warn) fail when a weekday of a timetabled day type resolves to no schedule at all, so a weekday never vanishes silently. Should one of these stops become a measurement station, a gap there stops the build.
  - The dev check below, which tests the assumption directly.
- **Since D79 (2026-12-02):** a version that leaves a weekday with no schedule at all now takes it from the most recent earlier version that covers it (`is_carried_forward`), so the coverage tests fail only where no earlier version does. The tests also check only the weekdays a version was in force on.
- **Dev check to run once AWS read access works** (Athena, `dev` database; `<the 7>` is the stops' NaPTAN ids, taken from the stops whose timetable lists a single-weekday name, `select distinct departure_stop_id from stg_timetable where schedule_name in ('Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays') and dt >= date '2026-11-18'`):
  1. Which schedule names each stop lists, per fetch date and version: `select line_id, departure_stop_id, direction, dt, poll_id, schedule_name, count(*) as departures, min(departure_minute_of_service_day) as first_minute, max(departure_minute_of_service_day) as last_minute from stg_timetable where departure_stop_id in (<the 7>) and dt >= date '2026-11-18' group by 1, 2, 3, 4, 5, 6 order by 1, 2, 3, 4, 6`.
  2. Whether any version lists both a generic name and a single-weekday name of the same day type, at any stop: `select t.line_id, t.departure_stop_id, t.direction, t.poll_id, m.day_type, array_agg(distinct t.schedule_name) as names from stg_timetable as t inner join timetable_schedule_day_types as m on t.schedule_name = m.schedule_name where t.dt >= date '2026-11-18' group by 1, 2, 3, 4, 5 having count_if(m.iso_day_of_week is null) > 0 and count_if(m.iso_day_of_week is not null) > 0`.
  3. Whether a single-weekday schedule is a full day or a handful of trains: compare, per stop, direction and fetch, the departures, first and last minute of each single-weekday schedule with those of a generic schedule of the same day type at the same stop (from query 1, or an earlier fetch before 18 November). A full day has a similar count and spans the morning to past midnight; a supplement has a few departures in a narrow window.
  If query 3 shows supplements, the rule must change to sum a single-weekday schedule with the generic one on its weekday; write that up as a new decision before changing the model.
- **Dev check results (20 November, dev staging to 18 November):**
  1. 16 stops now list single-weekday schedules (11 District, 5 Metropolitan), up from 7 on 18 November. None is a measurement station. The District stops fetched on 18 November list only "Wednesdays", "Thursdays" and "Friday" (some also "Tuesdays"), with no weekend or Monday schedule at all.
  2. No timetable version lists a generic name and a single-weekday name of the same day type, so the precedence rule is not exercised by real data yet.
  3. Each single-weekday schedule is a full day, not a supplement: for example Barking inbound has 293 departures on each of Wednesdays, Thursdays and Friday, 05:26 to 24:12 service time, a whole day of service. The replacement assumption holds.
  The build warns on 52 station-direction weekdays with no schedule (`assert_station_weekdays_have_a_schedule`), all at these non-measurement stops. **Recommendation:** accept as implemented; the class can move to `auto-apply` once accepted. The risk to watch: if TfL extends this format to a measurement station, the error test stops the daily build, as it should, and the stop needs this decision's rule, not a new allow-list.
- **Evidence:** hand-computed unit tests cover a stop with only Tuesdays, Wednesdays and Thursdays, a stop with a generic schedule beside "Wednesdays", and a normal stop. Downstream, `int_measured_hours_single_weekday_schedules` and `int_station_measured_hours_single_weekday_schedules` read a "Tuesdays" row and a generic row on a Tuesday and a Wednesday, and a "Fridays" service hour 25 on Saturday at 01:00 (the previous day's weekday).
- **"Daily" (added 2026-11-22):** from 20 November TfL sends five Bakerloo stops (Charing Cross, Maida Vale, Harlesden, Kenton, Wembley Central) one schedule named "Daily", which failed the prod build on main. Its journeys match those stops' Monday - Friday schedule exactly (305, 162 and 83 a direction, against 284 and 245 on Saturday and Sunday at Bakerloo stops on the 305 level), so it maps to `mon_thu` and `fri` with no weekday of its own. Weekends at those stops then have no schedule: the coverage test warns and the station view reads not measured, never good. None of the five is a measurement station. The same rows are on main in #58.
- **Scope:** none of these stops is a measurement station, so the league, the measured view and W46 do not change. Only the unpublished station views do, at these stops (16 as of 18 November), which now have scheduled headways again.

### D68. The Honesty Gap counts an hour only when two stations agree

- **Entered:** 2026-11-19. **Deadline:** 2026-11-22 18:00 UTC, as a reminder. **Class:** `never-default`, because it changes the meaning and the values of a published metric. **Default:** none. Please settle it before the 18 to 24 November figures are read, on 25 November.
- **Context:** under D42, an hour counted when the line was declared Good Service for the whole hour and one gated station-direction-hour had a long gap ending in it. One board dropping one train was therefore enough to count an hour. The next post asks whether TfL said Good Service while trains were missing from its own boards. The rule has to be stricter than one board, and it has to be fixed before the first full every-station week (18 to 24 November) is examined.
- **Rule** (`int_measured_hours.good_service_long_gaps`, `fct_line_measured_daily.honesty_gap_hours`, var `honesty_gap_min_stations: 2`). A Good Service hour with a gated measurement counts when:
  1. at least 2 distinct measurement stations of the line, other than termini, in the same direction, each have a gated station-direction-hour (`counts_for_reliability`) with at least one long gap ending in that hour; and
  2. that gap's whole span was declared Good Service. Every UTC minute from the minute of the train before to the minute of the train that ends the gap is Good Service (severity 10) and not missing. A minute with no status row also breaks the span.
- **Definitions:**
  - **Same hour:** the London calendar date and hour (0 to 23) of the arrival that ends each gap (D30).
  - **Same direction:** the `direction` on the boards after D65.
  - **Branches:** not distinguished. The line's status is line-wide, and two boards on two branches are still two independent boards.
  - **Termini:** included in the denominator and in long gap counts, but left out of the two-station count, as in D51 and D66. At a terminus one train can be listed on two platforms, which would look like two boards agreeing: the board artefact this rule filters out. Decided on 19 November, before the 18 to 24 November data was examined. The W46 table below was taken with termini included; the as-built figures with termini left out are under "W46 as built".
  - **Long gap:** unchanged (D34).
  - **Denominator:** unchanged (D42).
  - **Lines that cannot be corroborated:** a line with fewer than `honesty_gap_min_stations` core and branch measurement stations in `seed_measurement_stations` has no hour that can meet the rule. Lioness and Windrush have one core station each, and Liberty has none. Their `honesty_gap_hours` and `honesty_gap_share` are null, not 0, with `honesty_gap_withheld_reason: honesty_gap_not_corroborable`; 0 would read as TfL always being right on a line that was never measurable. `good_service_measured_hours` still counts. The rule reads the seed, not the day's rows, so a station closed for a day does not change it. A null day makes the week, or any window that includes it, null.
- **Evidence, W46 (9 to 15 November):** measured on the 50 measurement stations (Athena queries on the dev build from 48af00b, 18 November). The variants were:
  - A: D42.
  - B: whole span Good Service.
  - C: B plus two stations in the same direction. C is this rule.
  - D: B plus a gap of at least 10 minutes, given in hours.

  | Line | GS hours | A % | B % | C % | D hours |
  | --- | --- | --- | --- | --- | --- |
  | District | 27 | 85.2 | 85.2 | 51.9 | 19 |
  | Northern | 26 | 84.6 | 84.6 | 46.2 | 8 |
  | Piccadilly | 122 | 82.8 | 84.4 | 73.0 | 48 |
  | Metropolitan | 61 | 80.3 | 78.7 | 57.4 | 45 |
  | Jubilee | 82 | 75.6 | 75.6 | 62.2 | 38 |
  | Victoria | 106 | 65.1 | 65.1 | 49.1 | 11 |
  | Central | 45 | 64.4 | 64.4 | 53.3 | 19 |
  | Bakerloo | 107 | 47.7 | 47.7 | 25.2 | 17 |

  On the Elizabeth line and the Overground (weak evidence) and the Circle and Hammersmith & City (withheld), C falls to 0 to 28%. B alone changes almost nothing. C is the real filter.
- **W46 as built** (dev, 20 November, termini left out, this branch): Honesty Gap share of measured Good Service hours, one-station rule then this rule: District 85.2% to 51.9% (14 of 27 hours), Northern 84.6% to 42.3% (11 of 26), Piccadilly 82.3% to 71.8% (89 of 124), Metropolitan 78.3% to 50.0% (30 of 60), Jubilee 75.0% to 61.9% (52 of 84), Victoria 65.1% to 49.1% (52 of 106), Central 64.4% to 53.3% (24 of 45), Bakerloo 47.7% to 25.7% (28 of 109). Circle 30.1% to 8.1%, Hammersmith & City 49.1% to 27.2%, Elizabeth line 57.6% to 2.4%, Mildmay 67.2% to 1.6%, Weaver 19.0% to 0%. Liberty, Lioness and Windrush are null (`honesty_gap_not_corroborable`). These differ from the C column above for two reasons, not one. Leaving termini out, measured on this same build, moves only the Northern (46.2% to 42.3%), the Metropolitan (51.7% to 50.0%), the Mildmay (7.8% to 1.6%), the Elizabeth line (8.2% to 2.4%) and the Windrush (5.5% to 0%, before the null rule). The rest is build and data drift between the 18 November build (48af00b) and this one, which carries D67's single-weekday timetable rows (they feed the gate, so which hours are measured), D69 and data staged since: the denominators moved (Piccadilly 122 to 124 Good Service hours, Metropolitan 61 to 60, Jubilee 82 to 84, Bakerloo 107 to 109), the one-station figures moved with them (Piccadilly 82.8% to 82.3%, Metropolitan 80.3% to 78.3%, Jubilee 75.6% to 75.0%), and Bakerloo's corroborated hours rose from 27 to 28. So the Metropolitan's fall from 57.4% to 51.7%, and the whole of the Piccadilly (73.0% to 71.8%), Jubilee (62.2% to 61.9%) and Bakerloo (25.2% to 25.7%) moves, are drift, not termini.
- **Board dropout test, 17 November, M8:** a train seen at the stations before and after X, but not at X, was dropped by X's boards. Long gaps containing such a train were 0 of 47 on the Victoria, 0 of 78 on the Piccadilly, 0 of 70 on the Northern, 0 of 56 on the Metropolitan, 0 of 19 on the Bakerloo and 1 of 82 on the Central, but 27 of 45 on the District.
- **Pre-registration:** this rule was fixed on 19 November 2026 from the W46 evidence and the 17 November dropout test only. No Honesty Gap figure for 18 to 24 November was computed to choose it. The dropout test is to be repeated on 18 to 24 November and reported beside the result, not used to change it.
- **Alternatives considered:**
  - **Use the every-station data (M8) from 17 November, and fall back to the 50 stations before it.** Not taken, for three reasons:
    - the rule would change meaning mid-series, so W46 and 18 to 24 November would not be comparable;
    - station views never feed line scores (ADR-016);
    - with up to 58 stations a line, "two stations" would mean adjacent stations, a much weaker bar.
  - **Also exclude gaps that contain a single-board dropout.** Not taken. Two-station corroboration already rules out one board dropping a train as the sole cause of a counted hour. The test also needs M8 data, which does not exist before 17 November, and it cannot tell a fast train that skips X from a dropout.
  - **Two stations on the same branch only.** Not taken: the project has no branch model, and the status is line-wide.
  - **Leave termini out of the denominator and the long gap counts too, as D51 and D66 do for the gate and trains run.** Not taken: the denominator (D42) and the long gaps stay on every measurement station. Termini are left out of the two-station corroboration count only.
  - **A 10-minute floor (D).** Not taken: it filters by gap length, not by evidence, and the floor is arbitrary at both 2-minute and 10-minute frequencies.
- **Published files:** `honesty_gap_hours` and `honesty_gap_share` keep their names and types. Their values fall and their meaning tightens. Every archived week is rewritten with them (D39). `good_service_measured_hours` does not change. Nothing on the card changes, since D54 keeps the Honesty Gap off it. The contract's field description is updated, and `measured` gains `honesty_gap_withheld_reason` (null, or `honesty_gap_not_corroborable` for the lines above), so this needs a `schema_version` bump. One number is kept, not two side by side: publishing a strict and a loose Honesty Gap together would let either be quoted.
- **Remaining risk:** a train missing from every board still makes corroborated gaps (ADR-014, open item 2). On the District, two boards can each drop a different train in the same hour. Its figure should carry that caveat until the dropout test on 18 to 24 November is read.
- **Recommendation:** accept as implemented.
- **Settled 2026-12-03 (owner):** accepted as written. The rule stands as implemented: an hour counts only when two core or branch stations agree.

### D69. Planned works under a suspension or delay code are engineering works; overruns count

- **Entered:** 2026-11-19. **Deadline:** 2026-11-22 (a reminder only). **Class:** `never-default` (metric semantics; it moves Disruption Index, Good Service % and league ranks). **Default:** none; nothing ships until answered. **Recommended:** accept as implemented.
- **Context:** in W46 (9 to 15 November 2026) TfL labelled some planned engineering works Part Suspended or Severe Delays instead of Planned Closure or Part Closure: about 524 minutes on the Northern and 317 on the Suffragette. Only closure codes (4, 5) were engineering works, and `weight_planned` equals `weight_unplanned` for every code but Bus Service, so those minutes counted against the lines at full weight. That breaks PLAN 7.4: engineering works are left out of reliability.
- **Signals:** staging already parses `disruption.category` into `stg_line_status.is_planned` (`PlannedWork`). TfL can also file a works status as `RealTime`, with the works named only in the reason ("... due to planned engineering work"). Its other disruption fields (`closureText`, `type`) do not say whether works were planned.
- **Implemented:**
  - Seed column `severity_weights.is_works_when_planned`, true for Suspended (2), Part Suspended (3) and Severe Delays (6).
  - Seed `planned_works_reasons`: regular expressions on the lower-cased reason, each with a signal, `planned_works` or `overrun`. The patterns have no backslashes, because dbt-athena loads seeds through OpenCSVSerde, whose escape character is the backslash and which would turn `\b` into `b`. Word edges are `(^|[^a-z])` and `([^a-z]|$)`. "Unplanned" does not match.
  - Overrun patterns (generous, since a missed overrun hides a failure): `over[- ]?run` (overrun, overrunning, over-running, over running), `overran`, `late finish`, `finish(es|ed|ing)? late`, `taking longer than (expected|planned)`, `later than (expected|planned)`, `not (yet )?(been )?(completed|finished)`, `not (yet )?complete`, `(will|would) not be (completed|finished)`, `taking longer to (complete|finish)`. **An overrun match always wins** over both the `PlannedWork` category and a `planned_works` match.
  - Guards: a pytest check fails on any backslash in a seed CSV, and the singular test `assert_planned_works_patterns_match_as_loaded` runs the loaded seed on Athena against known reasons.
  - In `int_line_minute_status`, an entry with one of those codes is planned works when it is filed `PlannedWork` or its reason passes the sentence rule below, unless it matches an `overrun` pattern. It then weighs 0 and counts as a closure. The new column `planned_works_basis` (`planned_category` or `reason_text`) says why, and `is_planned` is set.
  - **Sentence rule (20 November).** TfL often puts two events in one status message, and the first version matched a planned-works pattern anywhere in the reason. Real W46 incidents were then scored as works, for example "Windrush Line: No service between Surrey Quays and New Cross Gate while we help a person taken ill on a train. NO SERVICE between New Cross Gate to Crystal Palace and West Croydon due to planned engineering works. GOOD SERVICE on the rest of the line." The lower-cased reason is now split into sentences at every full stop not followed by a digit (`regexp_split(..., '[.](?![0-9])')`), so a time such as "08.15" stays whole. A third seed signal, `disruption`, marks a sentence that reports a disruption. It is as generous as the overrun list, since a missed disruption sentence hides an incident in a mixed message: `no service` with up to four words between (`no northbound service`, `no piccadilly line service`, `no hammersmith & city line service`, `no northbound or southbound service`), `no trains`, `not stopping`/`not running`/`not calling` and the like, `will not stop`/`run`/`call`, `fewer trains`, `part suspended`/`severe delays`/`minor delays`/`part closure` (also run together), `buses replace`, `rail replacement`, `suspended`/`suspension`, `delay`/`delays`/`delayed`, `closed`, `reduced service` and `part closure`. The reason-text basis applies only when at least one sentence matches `planned_works` and every disruption sentence matches `planned_works` too. "Good service on the rest of the line" and "Tickets will be accepted …" are not disruption sentences. An `overrun` in any sentence still wins, and the `planned_category` basis is unchanged. A mixed message keeps its full weight: the status entry is one code for both events, and the incident in it is real. Signals are computed once per distinct reason of a works-when-planned entry, so the pattern join stays small. A sentence split by an abbreviation ("St. ") leaves a disruption sentence without its works wording, which keeps the weight rather than removing it. Splitting too often can only keep a weight; splitting too rarely could hide an incident, so the split errs towards more sentences.
  - The ADR-004 reduction is unchanged: an unplanned delay alongside still wins the minute, and only a minute won by the works entry is engineering works, in `rpt_engineering_works`.
  - Other planned codes keep their weight: Reduced Service 1.5, Minor Delays 1.
- **Tests:** unit test `int_line_minute_status_planned_works_under_unplanned_codes`, hand-computed. It covers:
  - a Part Suspended filed `RealTime` but worded as planned works, which becomes engineering works;
  - a Severe Delays filed `PlannedWork`, which becomes engineering works;
  - an overrun, filed either way ("overrunning", "taking longer than expected"), which still counts at full weight;
  - "unplanned engineering work" (the leading non-letter rule), which still counts;
  - a real delay on top of works, which counts at 3 (ADR-004);
  - a works entry tied at 0 with Good Service, which becomes engineering works;
  - a planned Reduced Service, which keeps 1.5.

  The pytest cases in `test_dbt_seeds.py` check each pattern against sample reasons, the disruption patterns against sample sentences, and the sentence rule against the real W46 reasons. The unit test `int_line_minute_status_planned_works_mixed_messages` reads the four real Northern and Windrush messages from W46 (two mixed, which keep weight 5, and two works only, which become `reason_text`); it also covers an overrun in a different sentence from the works wording (no basis), a Part Suspended with a null reason (no basis) and "No Piccadilly line service between A and B while we fix a signal failure. No service between C and D due to planned engineering works." (no basis). The existing cases are single-sentence reasons and keep their expected values. The singular test `assert_planned_works_patterns_match_as_loaded` checks each new disruption wording on the loaded seed.
- **W46 effect of the sentence rule** (dev rebuild of `int_line_minute_status+`, 20 November). Before it, `reason_text` covered 251 Northern minutes (4 reasons) and 139 Windrush minutes (4 reasons, all mixed with a person taken ill or a points failure at Denmark Hill). After it, 233 Northern minutes keep `reason_text` (the three works-only wordings) and none on the Windrush; the 18 Northern minutes of the Edgware signal failure message and the 139 Windrush minutes are scored again. An earlier draft gave 111 Windrush minutes from 3 reasons: that counted only the Part Suspended entries (1, 7 and 103 minutes) and missed the fourth mixed reason, filed Severe Delays: "Severe delays between Surrey Quays and Clapham Junction due to an earlier points failure at Denmark Hill. No service between New Cross Gate and Crystal Palace / West Croydon due to planned engineering work." (28 minutes). 111 + 28 = 139, the fall in Windrush works minutes from 976 to 837. Every one of these minutes is scheduled and was won by the works entry, so each moved minute is one engineering-works minute in `fct_line_weekly`. The wider disruption patterns and the full-stop split (20 November, later the same day) change no W46 minute: the dev rebuild gives the same table, and of the 629 distinct suspension and delay reasons since 2 November, and the 25 reasons of any code with planned-works wording, none changes basis under them.

  | Line | Before D69 | D69, first version | Sentence rule |
  |---|---|---|---|
  | Northern (index / Good Service % / works minutes) | 130.2 / 36.9% / 2545 | 121.2 / 38.5% / 2796 | 121.9 / 38.4% / 2778 |
  | Windrush | 170.0 / 71.6% / 837 | 166.4 / 73.0% / 976 | 170.0 / 71.6% / 837 |
- **Analyses:** `d69_planned_works_reasons` (entries by filing and wording, with the sentence-rule signals and shortened example reasons) and `d69_planned_works_impact` (moved minutes, index, Good Service % and rank before and after, per line) read reasons sentence by sentence with the same split as the model. The impact query is an upper bound; a dev rebuild of `int_line_minute_status+` gives the exact figures above.
- **Options:**
  1. **As implemented:** category or wording, overrun wins.
  2. **Category only:** trust `PlannedWork` alone. This misses works filed `RealTime`.
  3. **Score planned works at weight 0 but keep them scored.** A closed line would then look reliable. Rejected.
- **Risk:** a `RealTime` delay whose reason also mentions planned works elsewhere was excluded under the first version; the sentence rule closes that for messages with separate sentences. A reason that puts an incident and works in one sentence ("severe delays due to a signal failure and planned engineering works") would still be read as works. A works message whose works wording sits in a different sentence from its disruption ("No service between A and B. This is due to planned engineering works.") now keeps its weight; none occurred in W46. TfL does not always end a sentence with ". ": of 479 distinct suspension and delay reasons from 9 to 18 November, 11 have a full stop then a line break (CRLF), 150 a full stop then two spaces, and 4 a full stop directly before a letter (".Tickets"). Split on ". " alone, the last kind would join two sentences; the full-stop split handles all three. None of these reasons has planned-works wording, so no W46 figure moved.
- **Publishing:** this changes published values (index, Good Service %, rank, engineering-works hours) for lines with such works. Field meanings do not change.

### D70. Station views withhold their measured figures at an end of the line

- **Entered:** 2026-11-19. **Deadline:** 2026-11-22 18:00 UTC. **Class:** `never-default` (metric semantics and what the station files publish; station publishing is still off, so no published value moves). **Recommended default:** as implemented.
- **Context:** D66 took termini out of the line-level trains run share and left them in the station views. The same two faults reach every station figure that comes from the arrivals inference, not only the share. At an end of the line TfL lists departing trains with no direction (Uxbridge about 0 trains per timetabled train, Amersham 0.12, Wimbledon 0.01), and D65 never fills a direction at a turnback or for a terminating train. Those trains are neither counted nor given an arrival, so trains per hour, the median gap, long gaps and excess wait read as if service were thin. At other ends (Stratford 1.8, Richmond 2.3) one train is listed on two platforms and counts twice. Publishing a station page for an end of the line would show a reliability figure that is an artefact of the feed.
- **Option (a), implemented:** at an end of a line, `fct_station_weekly_measured` sets `measured_status` to `withheld` and `measured_withheld_reason` to `terminus`. `trains_observed`, `trains_per_hour`, `median_gap_minutes`, `long_gaps`, `long_gaps_per_100_hours`, `trains_on_boards_share` and `excess_wait_minutes` are null. `scheduled_trains`, `observed_hours`, `gate_judged_hours` and `gate_pass_share` stay, as for the other withheld reasons. The reason comes after `line_not_measured` and `shared_section_misfiled` and before the gate reasons.
- **Option (b), not taken:** show the figures with a label. The figures are wrong in both directions, so a label would not make them usable, and a map colour built on them would mislead.
- **What is an end:** `dim_line_station_role`, per line and station. A terminus is the first or last stop of any ordered route in the line's latest route sequences (this includes the end of every branch and of routes that turn trains back), or a `terminus` in `seed_measurement_stations` (D66). It is judged per line: a station that ends one line and is a through station on another is withheld on the first line's rows only.
- **Seeded termini on their own:** a `terminus` in `seed_measurement_stations` counts even when the latest route sequence does not list the station (full join). `terminus_source` says where each came from: `route`, `seed` or `route_and_seed`.
- **Short-working turnbacks may be caught:** a route that starts or ends mid-line (a short working such as Kennington, Tower Hill, Edgware Road or Arnos Grove) marks that station a terminus by route alone. The list of route-only termini, by line, is `transform/analyses/termini_marked_by_route_only.sql`; it is checked by a person before station publishing is switched on, and any mid-line station found there is fixed in the seed or the rule.
- **Turnbacks in the middle of a line:** a station where only some trains end their trip, and no route ends, is not a terminus here. D65 still treats any destination as a turnback for the day and does not fill platform directions there, so such a station can undercount departures; that is unchanged and not measured. It is the main open risk before station publishing is switched on.
- **Alternatives:** withhold only the share and keep the gap figures (the gaps are distorted by the same missing departures); derive the end from each day's destinations, as D65 does for turnbacks (it needs the whole line feed per week, and a short-turned train would withhold a through station).
- **Effect:** no published value moves while `STATIONS_PUBLISH_ENABLED` is off. The league, lines and measured view are unchanged. Station files gain the reason `terminus` and the summary can list it in `status_reasons`.

### D71. Countdown drift: how a prediction is matched and scored

- **Settled 2026-12-02 (owner):** option 1, as implemented, published per line and horizon in `journey/{iso_week}.json` once `JOURNEY_PUBLISH_ENABLED` is on. The caveat above goes wherever a figure appears.
- **Entered:** 2026-11-20. **Deadline:** 2026-11-23 12:00 UTC (a reminder only). **Class:** `never-default` (a new metric's definition; nothing is published until it is settled). **Default:** none; recommended as implemented.
- **Question:** does "2 min" on the board mean two minutes? New models `int_prediction_errors` and `rpt_prediction_accuracy` score TfL's countdown at 2, 5 and 10 minutes out, per line and London week. Methodology, section 3, "Countdown drift".
- **The caveat, to be stated wherever a figure appears:** the "actual" arrival is inferred from the predictions themselves: TfL's last prediction before the train left the board, at about one-minute poll resolution (PLAN 7.2). This measures how far TfL's countdown drifts before the end. It is not checked against an independent clock. Countdowns under 2 minutes are too close to the prediction that sets the arrival time and are not scored.
- **Definitions (as implemented):**
  - Source: the measurement-station feed (`int_inferred_arrivals`, from 4 November), not the every-station feed (`int_station_inferred_arrivals`, from 17 November). One consistent series from the first week, and termini can be left out from `seed_measurement_stations.role` (D66). The every-station feed would need station roles (`dim_line_station_role`, PR #46) and would start a second series on 17 November.
  - Lines: those `seed_vehicle_id_lines` links by vehicle id (D27). Out: District (unstable ids), DLR (no ids), and the lines not linked. Termini out (D66).
  - Matching: for each inferred arrival with a vehicle id and a direction, and each horizon, the prediction for the same vehicle id on the same board (request, stop, line, platform, direction) whose countdown at the poll (D40) is nearest the horizon, within 30 s either side, lower edge in, upper edge out. Polled no earlier than the horizon plus 30 minutes before the arrival (`prediction_accuracy_lookback_minutes`), so a held train up to 30 minutes late is scored as late rather than dropped; after the same train's previous arrival on that board; and before the sighting that sets the arrival time. Ties to the earlier poll. A board with no platform name is one board.
  - Signed error: actual seconds to arrival minus the countdown. Positive is later than the board said.
  - Weekly: eligible arrivals, matched share, nearest-rank median and p90 of absolute error, median signed error, share within 60 s, and real seconds per countdown minute (60 × total actual ÷ total predicted).
  - Minimum before a line-week-horizon is shown: 200 matched predictions (`prediction_accuracy_min_matched`). With 200, the p90 rests on 20 predictions above it. Every line clears it in every week so far, including the part weeks.
- **Options:**
  1. Accept as implemented (recommended).
  2. Bucket by time actually elapsed before the arrival, not by the countdown shown. That answers "how wrong was the board 10 minutes before the train came" rather than "how wrong is '10 min'". The countdown is what a passenger reads, so option 1 is recommended. On 17 November both give the same sign of bias on every line.
  3. Use the every-station feed from 17 November once station roles are merged: more stations, a shorter series.
- **Known biases:** only trains with an inferred arrival are scored. A train withdrawn or lost from the board more than 2 minutes out has no arrival, so it is in neither the matched share nor the errors. A train more than 30 minutes later than its countdown counts as unmatched. A prediction filed under Circle never matches an arrival filed under Hammersmith & City, or the other way round (D52), so read those two together.
- **Median:** nearest-rank, the lower middle value for an even count. `fct_station_weekly_measured` takes the mean of the middle two; if this is published, the project may want one definition.
- **Not published, not built in prod.** Both models carry the tag `exploratory`, which the daily prod build excludes; they are built on demand. Publishing would need a contract change (a `prediction_accuracy` block or file, a new flag defaulting off, a `schema_version` bump), described in the pull request.
- **Publishing prepared, 2026-12-01 (still pending).** Both models are now tagged `station`, so prod builds them daily in the station step, whose failure never fails the line-level build. `rpt_prediction_accuracy` has an enforced contract and is published per line and horizon in `journey/{iso_week}.json` (`schema_version` 0.10.0) only when the repository variable `JOURNEY_PUBLISH_ENABLED` is `true`; it is off. A horizon below the minimum, or in a week with arrivals on fewer than 7 days (`partial_week`), is published as not measured with null errors. The file lists `D71` in `open_decisions`. Switching the flag on is the owner's call and should follow settling this item.

### D72. Segment run times: which lines, which pairs, and what a time means

- **Settled 2026-12-02 (owner):** as implemented, with the publishing rules below: arrival to arrival with one dwell, at least 30 runs per band, Circle and Hammersmith & City withheld (D52), part weeks withheld, the Elizabeth line and Overground out. Published in `journey/{iso_week}.json` once `JOURNEY_PUBLISH_ENABLED` is on.
- **Entered:** 2026-11-20. **Deadline:** 2026-11-23 18:00 UTC (a reminder only). **Class:** `never-default` (metric semantics; a published figure would follow). **Default:** none; the models are built but nothing is published.
- **Context:** the every-station feed (M8) lets a vehicle id be followed from station to station, so the time between adjacent stations can be measured and the slowest and least predictable segments found per line (exploratory work toward v2).
- **Implemented** (`int_segment_run_times`, `rpt_segment_run_times_weekly`, both tagged `exploratory`, not published):
  - a run is two consecutive passes of one vehicle at stations next to each other in the line's latest route sequence, in the same direction;
  - dropped: a pair that is not adjacent, a direction change (a turnback), and a gap over 15 minutes (`segment_max_run_seconds`);
  - weekly per line, direction and segment: runs, p10, p50, p90 (nearest rank on exact values) and variability = p90 - p50; at least 30 runs (`segment_min_runs`);
  - **one dwell is included**, at an end that depends on how long the board keeps a train listed at the platform; not checked against the timetable;
  - **resolution is about 60 seconds at each end.** A pass is the expected arrival at the last sighting on the boards, so p10, p90 and variability include that timing noise, most on short segments, and fast runs near 0 s are dropped, which lifts p10 on those;
  - lines: those with `link_by_vehicle_id` in `seed_vehicle_id_lines`, which is Bakerloo, Central, Circle, Hammersmith & City, Jubilee, Metropolitan, Northern, Piccadilly and Victoria. The Metropolitan is included with `is_partial_id_line` and a `paired_share` coverage figure (`segment_partial_id_lines`).
- **Left out, to be revisited:** District (ids not stable, D27), DLR (no ids), and the Elizabeth line, Overground and Tram, whose ids are trip ids, not train ids. A trip id might still give a run time within a trip; it has not been checked.
- **Not checked:** skip-stop patterns (Metropolitan fast trains, Piccadilly past Turnham Green) against the route sequences; partial and current weeks are not flagged; adjacency is the latest route sequence applied to past weeks. The models are tagged `exploratory`, so the daily prod build does not run them.
- **Open points:** whether a published run time should be arrival to departure (no dwell), which the boards cannot give; whether Circle and Hammersmith & City, whose boards misfile trains between Baker Street and Liverpool Street (D52), should be withheld here too; and whether "slowest" is worth publishing at all when it mostly ranks distance.
- **Alternatives:** departure to arrival using the last sighting at each end; include the District with a flag; a minimum of 100 runs.
- **Publishing prepared, 2026-12-01 (still pending).** `int_segment_run_times` is tagged `station` (built daily in prod's station step). A new model, `rpt_segment_run_times_banded`, splits runs by the time band of the departure pass (the `time_bands` seed) for the journey panel, and is published in `journey/{iso_week}.json` (`schema_version` 0.10.0) only when `JOURNEY_PUBLISH_ENABLED` is `true`; it is off. Choices made conservatively, to confirm:
  - the Circle and Hammersmith & City are `withheld` (`shared_section_misfiled`), answering the open point above the way D52 does;
  - a line-week whose runs cover fewer than 7 London days is `partial_week` (`segment_min_days_with_runs`), so W47, which started on 17 November, never reads as measured; a full week with one day of no service is also withheld, which is strict;
  - a band needs `segment_min_runs` (30) runs in the week, the same minimum as a whole week; every segment ever run on the line gets a row per band of every week the line ran (`no_runs` when none), so nothing drops out silently;
  - the published time is arrival to arrival with one dwell, as built; the Elizabeth line and Overground stay out (`vehicle_ids_not_followed`), so the journey panel still has no measured run time for them;
  - `rpt_segment_run_times_weekly` (p10 and variability, "slowest segments") stays `exploratory` and unpublished.
- **Amended 2026-12-04 (engineer; changes which pairs are runs and which bands are published, owner to confirm in review).** A site reader found three stretches in the W48 journey file that cannot be right. Traced in dev from the raw boards:
  - *Metropolitan, Wembley Park to Willesden Green outbound (p50 324 to 352 s, paired_share 0.14 to 0.22).* TfL's Metropolitan route sequence from Amersham lists Willesden Green, which Metropolitan trains run through, and its boards list some of them as they pass. That closes the "skip-stop patterns" point under "Not checked" for this case. A station is now **run through** on a line when a TfL timetable stopping pattern on the line calls at the stations either side of it one after the other and no pattern on the line calls at it. Its passes are dropped and its neighbours are adjacent, so the segment is Wembley Park to Finchley Road (p50 448 to 463 s in W48 against a timetabled 7 to 8 minutes; inbound 424 to 429 s). Willesden Green is the only such station on a followed line in dev's timetables. A station some trains call at (the Piccadilly at Turnham Green) stays a stop.
  - *Piccadilly, Alperton to Park Royal eastbound (p50 726 to 833 s).* From Park Royal eastward the boards list each train under the vehicle id of the train in front: on 25 November, train 221 is "At Platform" at Park Royal at 07:44:56, three minutes after Alperton, and the same board then lists 221 "Left Alperton" for another 12 minutes, which is the next train (233 at Alperton). So the pass at Park Royal is the next train's, about one headway later. The ids are consistent on each side of the boundary, so the other segments are unaffected; westbound reads 153 to 171 s.
  - *Central, Roding Valley to Woodford inbound (p50 773 to 805 s).* A Hainault-loop train from Roding Valley that terminates at Woodford is listed with no direction as it arrives (so no pass), then reverses on platform 3 and is listed **inbound** to Hainault as it leaves. The direction-change rule cannot see the turnback, and the arrival at Roding Valley pairs with the departure from Woodford. The same labelling is why Woodford to Roding Valley outbound never reaches 30 runs (paired_share 0 to 0.04): it is `too_few_runs`, which is right.
  - Neither of the last two can be repaired from the passes alone: the id or the direction is wrong in TfL's feed. So `rpt_segment_run_times_banded` now also checks each band against the timetable: a band whose median run is more than `segment_max_timetable_ratio` (2.5) times the slowest run any TfL stopping pattern gives for the segment is `not_measured`, reason `implausible_run_time`, with null times. In W48 the two artefacts read 3.0 to 3.5 times that figure and every other measured band at most 1.65 (Central, Debden to Theydon Bois). A segment with no timetable is not checked (83 of the 2,627 measured W48 bands in dev, whose timetables stop at 20 November; prod has more). A band-level check withholds the median rather than cutting long runs, so real delays still reach p90.
  - Not adopted: a check against the reverse direction (often not measured, as at Woodford) or against the line's usual `paired_share` (low at branch splits by design).
  - W48 in dev: 2,639 measured bands before, 2,627 after. Removed: Wembley Park to Willesden Green (5 bands) and Willesden Green to Finchley Road (6); 4 Alperton to Park Royal and 2 Roding Valley to Woodford bands now `implausible_run_time`. Added: Wembley Park to Finchley Road outbound (5 bands). Every other band is unchanged. `schema_version` 0.11.0 adds the reason and the `segment_max_timetable_ratio` threshold.

### D73. Step-free outage hours are a lower bound, counted from sightings

- **Settled 2026-12-02 (owner):** the lower-bound reading, as implemented. Four weeks of feed exist (4 to 29 November), so it is published in the station files once `STEP_FREE_PUBLISH_ENABLED` is on.
- **Entered:** 2026-11-20. **Deadline:** 2026-11-23 18:00 UTC (a reminder only). **Class:** `never-default` (metric semantics; a publish is a separate, later step). **Default:** as implemented, unpublished.
- **Context:** the stop disruption feed (every 5 minutes) lists only faults that exist at the poll. It has no clear time, so how long a lift was out cannot be read, only how long it was listed.
- **Implemented** (`int_step_free_slots`, `int_step_free_outages`, `rpt_step_free_weekly`, tagged `station`, unpublished):
  - an outage is *seen* in a 5-minute slot when a successful poll in it lists a step-free outage for the station;
  - an episode is a run of seen slots. If a slot between two sightings was observed (a successful poll listed nothing), the episode ends; if no poll succeeded in between, the gap is unknown, the episode continues and the gap is counted apart as missing hours, never as seen and never as fixed;
  - hours seen are a lower bound: the outage began before the first sighting and ended after the last by an unknown amount. Episodes at the feed's first slot, or listed at its latest, are flagged;
  - planned works (appearance `PlannedWork`) are split from the rest;
  - a repeat offender has outages in 3 or more of the last 4 weeks, null until 4 weeks of feed exist.
- **Classifier fixed (new models only):** the old keyword match counted the "No Step Free Access -" headline TfL puts on escalator faults, delays and staff closures, and text saying step-free access remains available. `is_step_free_outage_text` strips the headline and needs the body to say a lift, ramp or step-free route is out. `fct_station_disruption_weekly` still uses the old match, because its `step_free_hours` go into the station JSON and that is a published figure: moving it to the new rule would cut it by about 6.5% for 9 to 15 November (3,529 to 3,299 hours). That is a separate change for the owner to approve. Measured precision and recall are in methodology "Step-free access".
- **No denominator:** no collected data says which stations have step-free access, so the report says how often an outage was seen, not how often access was available. A station never listed is not known to have step-free access.
- **Alternatives:** read the first sighting to the last as the outage's length (counts unpolled gaps as broken); end an episode at any gap (counts a missed poll as fixed); a TfL accessibility field for the denominator, which needs a new collector.
- **Not published.** See the PR notes for a possible flag-gated document.
- **Publishing prepared, 2026-12-01 (still pending).** `fct_station_step_free_weekly` gives every station and week a status, `outage_seen`, `none_seen` (nothing listed, at least half the week observed, `step_free_min_observed_share`) or `not_observed` (every figure null, never 0), with `rpt_step_free_weekly`'s hours. The station files carry it as `summary.step_free` and `step_free_history` (`schema_version` 0.10.0) only when `STEP_FREE_PUBLISH_ENABLED` is `true`; it is off. The recommendation above (wait for four weeks of feed) is met from W48: the feed started on 4 November. `fct_station_disruption_weekly.step_free_hours` still uses the old match and is unchanged, so with the flag on a station file carries both figures; the site is told to prefer the new one. Known limit: a week wholly inside an episode's unobserved gap has no sighting and reads `none_seen` when the network's share for the week is at least half.
- **Recommendation:** accept the lower-bound reading and keep it unpublished until four weeks of feed exist.

### D74. Disruption causes are the cause TfL names first, not the root cause

- **Entered:** 2026-11-20. **Class:** `never-default` (metric semantics; nothing is published). **Default:** as implemented; the table stays unpublished until the owner answers.
- **Context:** exploratory work toward v2, "What TfL says goes wrong": a weekly league of causes per line and network-wide, read from the status text.
- **Implemented:** seed `disruption_cause_patterns` (19 causes, a regular expression and a priority each), `int_status_causes` (per disrupted scored minute, the cause) and `rpt_disruption_causes_weekly` (per week, line and cause, plus the network: minutes, share of disrupted minutes, share of suspended minutes). The rule is the cause whose words start earliest in the lower-cased reason; priority only breaks a tie. A reason with no cause words, or none, is "No cause given". Missing, engineering-works and Service Closed minutes are never in it. Both models are tagged `exploratory`, so the prod build leaves them out until this is accepted.
- **What it claims, and not:** the cause as TfL names it. It is not the root cause: a points failure may be the real reason behind "train cancellations", and TfL names only the first of several. A text such as "train cancellations ... signal failure" counts for the cancellations. It also counts minutes, so a long suspension weighs more than many short delays.
- **Used by the late-trip checker (ADR-023, proposed):** the checker applies the same rule in Python to each reason TfL gave during a trip, to read a refund outlook. That outlook stays switched off until the owner accepts ADR-023, so nothing from D74 is published there either.
- **Choices to confirm:** "Suspended" for the suspended share means Suspended plus Part Suspended (Part Suspended is 84% of those minutes in W46); five causes were added to the first 14 (planned service changes, platform screen doors, track inspections, late running, congestion from other lines); a word that is a substring (fire, obstruction, flood) matches anywhere after a word boundary, so "firefighters" counts as fire.
- **Seed rule:** patterns never contain a backslash, because OpenCSVSerde drops it; `(^|[^a-z])` stands for a word boundary.
- **Alternatives:** weight causes by severity or time instead of minutes; count incidents (a cause per incident, not per minute); give each text every cause it names, with shares that sum above 100%; classify from the incident's whole run of texts; leave "No cause given" out of the denominator.

### D75. Board dropouts: a train seen either side of a station but not at it

- **Entered:** 2026-11-20. **Deadline:** 2026-11-23 18:00 UTC, as a reminder. **Class:** `never-default`, because it defines a new metric. Nothing is published and no published figure moves: the models are new, the Honesty Gap is untouched, and no publish flag or `schema_version` changes. **Default:** none.
- **Context:** D68 pre-registers a dropout test, to be reported beside the 18 to 24 November Honesty Gap and not used to change it. The 17 November test was an ad hoc query. This puts it in the build, so it can be rerun every week and checked.
- **Rule** (`int_board_dropouts`, `rpt_board_reliability_weekly`, seed `seed_board_dropout_lines`, staging `stg_timetable_stop_intervals`):
  1. A train's consecutive vehicle-id passes (`int_station_vehicle_passes`) at A, X and C, three stations in a row on one of the line's latest routes, are **shown** at X.
  2. Consecutive passes at A then C, with X the only station between them on the line's routes, are a candidate. X's own listings decide it, from 10 minutes before the pass at A to 2 minutes after the pass at C, in the trip's direction (A's and C's, when they agree) or with none. A listing in the other direction is the train's previous trip and is ignored; when A and C disagree, any direction counts. If X listed the train within 120 s of arrival, it was **shown**: its pass was out of order, or had no direction (D65). Otherwise it was **dropped**: `never_listed`, or `listed_not_arriving` (on the board but gone before arrival).
  3. **Not judged:**
     - lines the seed leaves out: the DLR (no ids), the Elizabeth line (run-through services and no timetable), the Waterloo & City (no middle station);
     - trains whose run from A to C (with the same margins) overlaps a collection gap in the line feed (D28): X's boards were not read, and missing data is never a verdict on them;
     - termini, as in D66 and D70;
     - stations where a dropout could not be seen, because A and C are next to each other, or three or more stops apart, on another route (Mornington Crescent);
     - stations a TfL timetable stopping pattern runs through (`stationIntervals`). This covers the Piccadilly at Turnham Green and the Metropolitan between Wembley Park and Finchley Road. Shown and dropped trains are both left out there;
     - passes at A and C more than 20 minutes apart (`board_dropout_max_span_minutes`).
  4. **Report:** per ISO week, line and station, the trains judged, dropped and never listed, and the dropout share. Per line, the same totals, plus the share of the measured view's long gaps (scheduled, gated hours, D34) at these stations that contain a dropped train at the same station and direction, with the pass time taken as halfway between A and C. The long-gap count is repeated for the core and branch measurement stations alone, D68's ground. Neither is limited to Good Service hours.
  5. **Reproducible:** routes and timetable stopping patterns are read as fetched by the last day of the build window, so rebuilding a past week gives it the same exclusions. A share needs at least 100 judged trains (`board_dropout_min_trains`) or 20 long gaps (`board_dropout_min_long_gaps`). Below that it is null.
- **The District:** it is shown, with `line_caveat: unstable_vehicle_ids`. Leaving it out would hide the one line where D68 found that dropouts explain long gaps, the result D68 asks to be repeated. Unstable ids make its figure a mix of board and identity errors, which the caveat says.
- **Also caveated:**
  - The Circle and the Hammersmith & City (`shared_section_misfiled`, D52): a train filed under the other line reads as a dropout.
  - The Overground (`no_stopping_patterns`): it has no timetable, so every train is taken to stop at every station.
- **Evidence, dev, 17 November 12:37 UTC to 18 November 01:19 UTC** (every-station window, build from this branch, 20 November):

  | Line | Judged | Dropped | Share | Long gaps with a dropout | 17 Nov test: share; gaps |
  | --- | --- | --- | --- | --- | --- |
  | Bakerloo | 5,608 | 10 | 0.18% | 1 of 59 | 0.9%; 0 of 19 |
  | Central | 13,925 | 44 | 0.32% | 0 of 136 | 0.4%; 1 of 82 |
  | District (caveat) | 13,345 | 208 | 1.56% | 25 of 46 (54%) | 1.6%; 27 of 45 |
  | Jubilee | 11,400 | 7 | 0.06% | 0 of 59 | 0.3% |
  | Metropolitan | 3,325 | 52 | 1.56% | 0 of 103 | 7.3%; 0 of 56 |
  | Northern | 20,146 | 5 | 0.02% | 0 of 158 | 2.4%; 0 of 70 |
  | Piccadilly | 12,117 | 18 | 0.15% | 1 of 260 | 3.1%; 0 of 78 |
  | Victoria | 8,059 | 32 | 0.40% | 0 of 59 | 6.9%; 0 of 47 |
  | Circle (caveat) | 2,713 | 72 | 2.65% | 0 of 3 | |
  | Hammersmith & City (caveat) | 4,820 | 2 | 0.04% | 0 of 24 | |
  | Tram | 2,781 | 109 | 3.92% | 14 of 110 (12.7%) | |

  The six Overground lines read 0 to 0.12%, with too few long gaps to judge. Leaving the Elizabeth line out removes 189 dropped trains of 5,813 (3.25%; the 17 November test gave 7.9%). Every measured line has enough judged trains for a share, and 330 of 463 station rows do. Across all lines, 564 of 110,282 judged trains were dropped (0.51%). No train was left out for a collection gap in this window.
- **What the evidence says:**
  - The long-gap result repeats: on every Tube line except the District, almost no long gap holds a dropout. On the District, 25 of 46 do, and all 25 are at Earl's Court (of its 34 long gaps). On D68's own ground, the core and branch measurement stations, it is 25 of 46 on the District and none on any other Tube line: Bakerloo 0 of 24, Central 0 of 87, Jubilee 0 of 34, Metropolitan 0 of 50, Northern 0 of 77, Piccadilly 0 of 85, Victoria 0 of 59.
  - The dropout shares are lower than the 17 November test on the Victoria, Metropolitan, Northern and Piccadilly lines. The 17 November query is not in the repository, so the causes cannot be traced exactly. On this build, three effects that a plain "no pass at X" count would include are taken out:
    - Bank-branch trains at Euston then Camden Town, which would read as dropped at Mornington Crescent (`dropout_undetectable`, 982 trains, with pairs further apart on another route);
    - Piccadilly trains through Turnham Green, and Metropolitan trains from Wembley Park to Finchley Road (`timetabled_run_through`, 341);
    - out-of-order passes, and listings without a direction, which X's own listings show were on the board (550 trains across all lines on the first build without the check, 1,114 dropped against 564 now).

    None of these explains the Victoria line's 6.9%. On this window only 48 of 8,693 Victoria pass-to-pass hops skip one station, which holds any definition of this kind to about 0.6%.
  - Dropouts cluster on one platform, not spread across a line:
    - Northwick Park: 39 of 39 southbound trains, and none of its southbound platform's trains appear in the line feed at all;
    - Turnham Green on the District: 83 of 150 westbound;
    - Earl's Court: 106 of 495.

    These are worth a direct look before any figure is quoted.
- **Worst 10 stations with at least 100 judged trains** (share, dropped of judged):
  1. Turnham Green, District: 38.4%, 83 of 216
  2. Northwick Park, Metropolitan: 28.7%, 43 of 150
  3. Earl's Court, District: 21.4%, 106 of 495
  4. Woodside, Tram: 4.7%, 5 of 107
  5. Coombe Lane, Tram: 4.0%, 4 of 100
  6. Blackhorse Road, Victoria: 3.3%, 16 of 486
  7. Leytonstone, Central: 3.2%, 15 of 470
  8. Stockwell, Victoria: 2.8%, 13 of 463
  9. Upminster Bridge, District: 2.4%, 5 of 209
  10. Fairlop, Central: 2.3%, 4 of 173
- **Limits:**
  - It is a floor. A train missing from two boards in a row, or from every board, is not judged.
  - "Shown" means TfL's API listed the train, not that a platform display did.
  - Timetable stopping patterns come only from the stations fetched so far: the daily one-seventh slice (ADR-016) had covered 6 to 23 departure stations a Tube line by 19 November. A run-through pattern not yet fetched would read as dropouts. Northwick Park's southbound trains are not that, since none of them appear at all.
  - The window is one weekday afternoon and evening.
- **Alternatives considered:**
  - **Exclude the District.** Not taken, for the reason above.
  - **A hand-kept skip seed for fast services.** Not taken, because TfL's timetables carry the stopping patterns. The Elizabeth line, which has none, is left out instead.
  - **Count a train as dropped whenever it made no pass at X, as the 17 November test did.** Not taken: on this window most of those trains were on X's board (out-of-order passes, no direction).
  - **Drop `listed_not_arriving` from the count.** Open: a train shown far out that then vanishes is still a board failure to a passenger, so it counts. The split is kept so either reading can be taken.
- **Recommendation:** accept as implemented, as an unpublished check reported beside the Honesty Gap for 18 to 24 November. Look at Turnham Green, Northwick Park and Earl's Court before any station is named in public.

### D81. Was a trip late: what "took", "usual" and the verdicts mean

- **Entered:** 2026-12-25. **Deadline:** 2026-12-28 12:00 UTC, as a reminder only. **Class:** `never-default` (metric semantics and publishing: it decides what a passenger is told about their own trip). **Default:** none. See ADR-022.
- **Amended 2026-12-29 (owner):** Christmas and New Year times are neither answered nor compared with (Special timetable, below). A recheck of the answers on 2026-12-29 found that Boxing Day and the night after it were being compared with ordinary Saturdays and Sundays, so early trips read as late. Christmas Day itself has no service, so it was never answered as late.
- **Settled 2026-12-26 (owner):** accepted as written, with the questions from review decided as recommended:
  - **Trains that turn back:** D81's rule stands (Took, step 2). In the check against TfL's incident reports, the longest delays all match reported suspensions, with no sign of a turned-back train read as one slow ride.
  - **Strike note:** shown on every day whose strike is `held`, `announced` or `outcome_unknown`, the days left out of usual. It says a strike was called, which is true whether or not it went ahead.
  - **Late heading:** "Longer than usual by 15 minutes or more", not "Late", since usual is what trains did on other days, not TfL's timetable.
  - **A No on a strike or disruption day** keeps the No colour. The word answers the time question; TfL's words and the strike note sit under it.
  - **A bad `late_days` input** to a manual `transform-daily` skips only the late-trip load, with a warning, so the league and station builds still run.
  - **Before launch:** a check against TfL's incident reports replaces the 10-trip check (ADR-022, Consequences).
- **The question:** a line, two stations A and B on it with no change between them, and a London time T from 28 days ago up to now.
- **Pass times are predictions.** `pass_time` in `int_station_vehicle_passes` is the expected arrival at the train's last sighting on the boards, not an observed arrival. It is used as the time the train was at the station for both A and B. The error is about a minute either way. The check before launch (ADR-022) tests the verdicts against TfL's incident reports, not the minutes, so the page says times are estimates to about a minute.
- **Which pairs:** B must follow A on at least one of the line's ordered routes, in its latest route sequences; the directions in which it does are the trip's directions. Otherwise there is no direct train and the question is refused (422). A pair with an end of the line at either end (`is_terminus` in `dim_line_station_role`) is also refused in the first version: a train ending its run there carries no direction and gets no pass (D65), and a train starting there sits on the board before it leaves, so neither time is reliable. The count in ADR-022 showed the effect on the Victoria line at Walthamstow Central.
- **Took:**
  1. A candidate is a pass at A in one of the trip's directions with `pass_time` from T (inclusive) to T + 90 minutes (exclusive).
  2. Its arrival is the first pass at B by the same `vehicle_id`, in the same direction, after the pass at A and less than 2 hours after it, with no other pass of that vehicle at A in that direction in between. So a vehicle id that comes round again later is not joined to its earlier lap.
  3. A train that turns back, or takes another branch, before B never passes B in that direction, so it is not a candidate.
  4. Took is the earliest arrival over all candidates, minus T. It includes the wait on the platform, because a passenger's delay does too.
- **When the data cannot answer** (each gives `not_known`, with its reason):
  - **Not loaded:** the London dates of T and of T + 3 hours 30 minutes (90 minutes to leave, 2 hours to arrive) must both be loaded.
  - **Special timetable** (added 2026-12-29): T falls on a Christmas or New Year service day, from 05:00 on 24 December to 05:00 on 27 December, or from 05:00 on 31 December to 05:00 on 2 January. TfL runs special timetables then: Christmas Eve closes early, Christmas Day has no service, Boxing Day starts late with no Night Tube after it, and New Year's Eve runs all night. An ordinary day is no guide to those times. A service day runs from 05:00 to 05:00, so the small hours after each of these days count with it. The check is on the time asked, or a comparison day's same clock time: a trip that starts just before a period and runs into it still counts. All of 24 December is left out, including the daytime hours when service is near normal, as the safer choice. Easter and the other bank holidays are not covered: TfL runs a Sunday service on them, which the Kinds rule already handles.
  - **Outside service hours:** T is outside the line's hours in `line_operating_hours.csv` for its London day, counting the previous day's hours past midnight, as `int_line_minute_status` reads them. The seed goes by weekday, so a bank holiday keeps its weekday's hours here.
  - **Collection gap:** two successful arrivals polls for the line more than 150 seconds apart (`collection_gap_seconds`, as the station views use it), with the time between them overlapping T to the earliest arrival, or T to T + 3 hours 30 minutes when no train arrived.
- **Usual:** the median of took for the same pair at the same London clock time on comparison days: the other loaded days of the same kind among the 56 London days before today. At least 5 comparison days are needed, or the answer is `not_known`.
  - A comparison day counts only when a train made the trip within the 90 minutes, no collection gap overlaps its window, it is not a strike day, the time does not fall on a Christmas or New Year service day (above), and the clock time happens exactly once on it (a time in the hour skipped or repeated on a clock-change day drops that day).
  - **Kinds:** weekday (Monday to Friday), Saturday, Sunday. An England and Wales bank holiday counts as a Sunday, as TfL usually runs a Sunday service on one. The list is gov.uk's, kept with the service.
  - **Why 56 days before today:** 28 days hold only four Saturdays and four Sundays, so a weekend question could never reach 5 comparison days. Counting back from today rather than from the asked day means any day in the last 28 has 7 other days of its kind to compare with, from one 56-day store. The alternative is a floor of 3 for weekends, which makes the median much less stable.
  - **Strike days**, left out: dates of a `seed_industrial_action.csv` row for the Tube or for the line whose status is `held`, `announced` or `outcome_unknown`. That is the strikes-excluded league's rule (D60) plus `outcome_unknown`, since a comparison day is better dropped than doubtful.
- **Longer than usual:** took minus usual, rounded down to whole minutes. The verdict uses the same figure, so the page never shows 15 minutes beside "within 15 minutes".
- **TfL said:** the line's status and TfL's own words from `int_status_intervals` between T and the arrival (or T + 90 minutes when no train arrived), quoted, in time order. If the status was not recorded for part of that time, the page says so. No cause is named (D74 is unmeasured). ADR-023 (proposed) stores the cause D74's rule gives each reason, but neither the page nor the API shows it until ADR-023 is accepted.
- **Verdicts, checked in this order:**

  | Order | Verdict | When | What the page says |
  | --- | --- | --- | --- |
  | 1 to 3 | `not_known` | not loaded, or a Christmas or New Year special timetable; outside service hours; a collection gap (above) | the reason, in plain words |
  | 4 | `no_train` | no candidate arrives at B | "We saw no train make this trip in the next 90 minutes" |
  | 5 | `not_known` | fewer than 5 comparison days | the reason, in plain words |
  | 6 | `late_15` | took is 15 or more whole minutes longer than usual | "Longer than usual by about N minutes", and the refund note |
  | 6 | `not_late_15` | otherwise | "Within 15 minutes of usual" |

  `no_train` can still come from a train the boards never showed at A or B (D75) or a broken vehicle link (D27), so its text says what was seen, not that no train ran.
- **Strike days:** a question about a strike day gets a verdict as normal, and the page adds that TfL does not refund delays caused by strikes.
- **Time:** T is London time. The service turns it into UTC once, with the IANA `Europe/London` zone, and turns the same clock time into UTC on each comparison day. In the hour that repeats when the clocks go back, it says the time is ambiguous and offers both readings, as times with their UTC offset. A time in the hour skipped in March is refused. Storage stays in UTC. This is London-time logic outside dbt, recorded as an exception in ADR-022.
- **Refund note** (with `late_15` only): "TfL may refund a Tube trip delayed by 15 minutes or more. It does not refund delays it says were outside its control, such as security alerts, customer incidents and bad weather, or planned works and strikes. Only TfL can decide." With a link to TfL's refunds page. To be checked against TfL's current Conditions of Carriage before launch.
- **Never:** say a refund is owed, or treat missing data as on time or as late.
- **Amendment proposed in ADR-023 (2026-12-29, not settled):** with `late_15`, the refund note becomes a refund outlook (likely, unlikely or hard to say), read from the causes TfL's status named during the trip, and a strike day's note moves into it. The rest of D81, including the line above, is unchanged. The outlook is built but switched off (`SHOW_REFUND_OUTLOOK`), so the live page keeps the refund note until the owner accepts ADR-023.
- **Lines shown (owner, 2027-01-01):** the checker answers for the Central, Bakerloo, Jubilee, Northern and Victoria lines, the four others having passed the incident check of 2026-12-29 (ADR-023). The Piccadilly is loaded and hidden. Nothing else in D81 changes, and the refund outlook above is still not settled.
- **Alternatives considered:**
  - **Measure from the train the passenger boarded.** Not possible: Tube timetables carry no trip ids, and the service cannot know which train someone caught.
  - **Compare with the timetable.** Not taken: the project uses timetables for scheduled headways at a stop, not for run times between stations, and the observed median already includes the normal wait.
  - **A mean instead of a median.** Not taken: one suspension in the comparison days would move a mean by several minutes.
  - **Count a comparison day with no train as a very long trip.** Not taken: "usual" is meant to be an ordinary day, and a suspension on a comparison day would otherwise pull it up.
- **Recommendation:** accept as written. The judgements in it are the 90-minute window (longer turns more suspensions into a very large `late_15`, shorter turns them into `no_train`), the 56-day comparison counted back from today, bank holidays as Sundays, and rounding down.

### D82. Rate limits and a cap on database work for the late-trip checker

- **Entered:** 2027-01-01. **Deadline:** 2027-01-04 12:00 UTC, as a reminder only. **Class:** `never-default` (a security boundary, and the free plans' quotas). Built as recommended below, with every limit adjustable by an environment variable, so the owner can change or switch off any of it without a code change.
- **The problem**, found by a security review on 2027-01-01: the service had no rate limit of its own, only the query-length caps and the 2-second statement limit. Every request that needs data opens a fresh database connection, and the sync routes run in a thread pool of 40, so a loop over `/trips` could hold dozens of connections at once. That keeps the free Neon database awake and pushes it to scale up, which burns its monthly compute allowance (100 CU-hours, about 400 hours at the smallest size), and it could reach the connection limit. The worst case is a slow or suspended free service, not lost data: the service's user can only read. The `/mcp` endpoint planned next, inside the same app, would bring automated clients that call in bursts.
- **What is built** (`late/mtd_late/limits.py`, as ASGI middleware in front of every path, mounted applications included):
  1. **Per client:** a token bucket per client address on every path except `/live`, `/style.css`, `/share.png` and `/favicon.ico`. Over it, **429** with `Retry-After`: a plain JSON message from the API, the page's own "Sorry" card from the page (the page's style sheet, no script, the same content security policy).
  2. **For everyone, whoever the client says it is:** a global token bucket, and a cap on requests that may reach the database at once. Over either, **503** with `Retry-After` and "The checker is busy just now. Try again in a few seconds." The in-flight cap asks for 5 seconds; the global bucket for the time until its next token, usually 1. Neither refusal spends the client's own allowance or everyone's, since the refusal is the service's.
  3. **Database slots:** every read takes one of a few slots before it connects (`Database.reading`), waiting at most a few seconds, then 503 with `Retry-After: 5`. Tool code gets the same `Database` and slots from `app.state`, so tools and routes share one cap. A database that cannot be reached now also sends `Retry-After: 30`.
  - 429 and 503 carry `Cache-Control: no-store`, and every response keeps the security headers. `/live` and the other free paths are async, so they never queue behind database work in the thread pool, and the host's health check and the keep-awake pings are never refused.
- **Defaults, from how the page is used and the free plans:**

  | Variable | Default | Why |
  | --- | --- | --- |
  | `LATE_LIMIT_CLIENT_BURST` | 30 | One question is 1 to 4 limited requests: the page, a line pick once several lines are shown, the question, and sometimes a second reading of a repeated hour. The style sheet, picture and favicon are free. Checking ten commutes in a row is 11 to 40; 30 covers that and most offices sharing one address. |
  | `LATE_LIMIT_CLIENT_PER_MINUTE` | 12 | One request every 5 seconds once the burst is spent, about 3 questions a minute. A full bucket comes back after 150 seconds idle. A script looping over `/trips` gets 720 an hour at most. |
  | `LATE_LIMIT_GLOBAL_BURST`, `LATE_LIMIT_GLOBAL_PER_SECOND` | 60, 5 | The free Render service has a tenth of a CPU. This holds a burst from many addresses to what it can serve, far above what people asking questions need. |
  | `LATE_LIMIT_IN_FLIGHT` | 16 | Requests past the limits that may be inside the app at once, waiting for a slot or reading. Well under the thread pool's 40, so a queue never starves it. |
  | `LATE_DB_SLOTS` | 4 | A lookup takes about 0.2 s on Render, so 4 connections answer about 20 questions a second, far past real use, against Neon's connection limit of about 100. Few connections keep the compute near its smallest size. |
  | `LATE_DB_WAIT_SECONDS` | 3 | A queued request waits at most this long for a slot, then gets 503. |
  | `LATE_LIMIT_CLIENTS` | 10,000 | The size bound of the table of clients: at most a few MB. Past it the client seen longest ago goes. |
  | `LATE_CLIENT_ADDRESS_HEADERS` | `cf-connecting-ip,true-client-ip,x-forwarded-for` | Where the address is read from, in order (below). |
  | `LATE_LIMITS` | on | `0` switches off the per-client and global buckets. The in-flight cap and the slots stay. |

  A bucket must hold at least one request (1) and its rate must be above 0; the counts must be at least 1. A value that is not a number, or breaks these, is logged once by name (`"event": "bad_setting"`) and the default is used, so a typo never stops the service starting and a 0 never locks everyone out. `LATE_LIMITS=0` is the only off switch.

- **Client identity and trust.** Render fronts every web service with Cloudflare and its own load balancers (live responses carry `server: cloudflare`, `cf-ray` and `x-render-origin-server: Render`), so the peer the service sees is a proxy. The address is taken from, in order:
  1. `CF-Connecting-IP`, which Cloudflare sets to the address that connected to it ([Cloudflare's request headers](https://developers.cloudflare.com/fundamentals/reference/http-request-headers/)). Render's own guide recommends it for public services ([Render, PocketBase guide](https://render.com/articles/host-pocketbase-on-render)). Forged only by a request that does not pass through Cloudflare, such as one over Render's private network; this service has no such callers.
  2. `True-Client-IP`, the same value under another name. Cloudflare adds it only on Enterprise plans when switched on, and otherwise a client-sent one may pass through, so it is used only if the first is missing.
  3. The first entry of `X-Forwarded-For`. Render's guide says to read it ([Render, DDoS article](https://render.com/articles/how-render-handles-ddos-attacks)), but Cloudflare and Render append to it, so a client that sends its own controls the first entry ([Render feedback thread](https://feedback.render.com/features/p/send-the-correct-xforwardedfor)). Forgeable by anyone.
  4. The peer address, the proxy's on Render, the real client's when run without one.

  An IPv6 address is counted by its /64, the smallest block one subscriber is usually given, so one host cannot take a fresh bucket for every request by moving through its own addresses. An IPv4-mapped IPv6 address counts as the IPv4 address, and each way of writing an address counts as one. Today `late.karshvashi.com` has no AAAA record, so clients reach it over IPv4; this is for the day it gains one. People behind one IPv6 /64, a household or a small office, share one allowance, as they already do behind one IPv4 address.

  A forged address only buys a fresh per-client bucket. It cannot get past the global bucket, the in-flight cap or the slots, which do not depend on the address. Filling the client table with made-up addresses only pushes out the oldest entries, which then start again with a full bucket. The request log records which source was used (`client_source`, a header name or `peer`), never the address, so the owner can check after a deploy that live traffic shows `cf-connecting-ip`.
- **Privacy.** ADR-022's promise holds: the logs hold no address and no question. Addresses are hashed (BLAKE2b, 16 bytes) with a key drawn at random when the process starts, the hashes live only in memory, and an entry goes once its bucket would be full again (150 seconds idle by default) or when the table is full. A restart forgets them all; nothing is written anywhere.
- **Connections: capped per-request connections, not a pool.** Kept one connection per read, with the slot cap in front. A pool would save the connection set-up (tens of milliseconds) but: the free database scales to zero after 5 idle minutes, so pooled connections die with it and every first request after a quiet spell would meet a dead one and need a retry path; a warm pool's periodic checks would keep the compute awake and spend the allowance the limits are meant to save; and `psycopg_pool` would be a new dependency in the image. The cap gives the one thing a pool would add here, a bound on connections, without those costs.
- **Costs for the planned `/mcp` mount.** `LimitMiddleware` takes rules of path prefix and `Cost` (tokens per request, whether it reaches the database, whether refusals are a page). The mount can be given its own cost, for example more tokens a call. For a long-lived stream, give it `reads_database=False`, so it does not hold an in-flight place for the stream's life; each tool read still takes a database slot. `Database.reading` blocks its thread (the wait for a slot, then a blocking connect), so async tool code must call it through `starlette.concurrency.run_in_threadpool` or `anyio.to_thread.run_sync`, never on the event loop, or every request stalls behind it, `/live` included.
- **Alternatives considered:**
  - **Rules at the owner's own Cloudflare zone** (rate limiting rules on `late.karshvashi.com`, with the record proxied). Not taken now: it needs the owner's account and the record proxied through the owner's zone, in front of Render's own edge. It stays the better answer to a real flood, since it stops traffic before it reaches the free service; the runbook says how.
  - **A paid plan** (Render's always-on instance, Neon's paid compute). Not taken: money, and it raises the ceiling without limiting anyone.
  - **A shared store for the buckets** (Redis or the database). Not needed: the service runs as one process, and keeping the buckets in memory is what keeps addresses out of any store.
  - **A connection pool.** Above.
  - **Only per-client limits.** Not enough: any header can be forged somewhere, and a spread of addresses gets past a per-client limit.
- **Recommendation:** accept as built, with the defaults above.

## Settled on 2026-12-02, with the detail

### D79. A timetable that drops weekdays keeps the earlier schedule for them

- **Entered and settled:** 2026-12-02 (owner). **Class:** `never-default` (metric semantics: it decides which trains a day is measured against).
- **Context:** the reference job fetches each stop's timetable about once a week. On Monday 30 November 2026 TfL returned, for 13 measurement-station stops on the Circle, Hammersmith & City and Piccadilly (among them 940GZZLUKSX, 940GZZLUUXB, 940GZZLUVIC, 940GZZLUBST, 940GZZLULVT, 940GZZLUBKG, 940GZZLUHSC, 940GZZLUCKS, 940GZZLUGPK and 940GZZLUHRC), the weekday schedule renamed "Mondays" in place of "Monday - Thursday" or "Monday - Friday", with the same journeys (Piccadilly at Uxbridge: 50 and 50; Circle at King's Cross: 239 on "Monday - Friday" to 237 on "Mondays" and 239 on "Friday"). The seed maps "Mondays" to Monday only (D67). That version stays current until the next weekly fetch, so Tuesday to Thursday had no schedule, `int_measured_hours` would have dropped those days without a trace, and `assert_measurement_station_weekdays_have_a_schedule` stopped prod `transform-daily` from 30 November (runs 46436849432 and 46753292898), holding back the W48 measured view.
- **Decision:** carry forward. Where a timetable version (line, stop, direction, valid_from) has schedules for a day type but none, generic or its own, for one of its weekdays, that weekday takes the schedule of the most recent earlier version of the same timetable that covers it. Nothing is invented: with no earlier version covering the weekday, it stays a gap and the coverage tests fail (measurement stations) or warn (other stations) as before. A weekday the newer version does schedule is never overridden.
- **Implemented:** `int_scheduled_headways` adds the carried rows: the earlier version's rows for that day type and weekday, pinned to the weekday (`iso_day_of_week`), with the newer version's `valid_from` and `valid_to`. `is_carried_forward` flags them, `carried_from_valid_from` names the source version (null when that is a timetable's first version), and `source_detail` keeps the source schedule's name ("Monday - Thursday"). Only versions that are not themselves carried count as sources, so a run of partial fetches reaches back to the last full one. `int_measured_hours` and `int_station_measured_hours` read the rows unchanged: they already match a weekday's own rows, and hours past midnight on the previous day's weekday. `assert_carried_schedules_come_from_an_earlier_version` checks the carried rows, and `assert_carried_schedules_are_recent` warns when a current version runs on a schedule carried from a fetch more than 14 days older, a second partial fetch in a row. The coverage macro also now checks only the weekdays a version was in force on, so a version replaced before a weekday came round is not a gap.
- **What it changes:** Tuesday to Thursday from 1 December at those 13 stops are measured against the 16 November weekday timetable, as they would have been had TfL kept the name, instead of being left out. In dev, 1,446 hourly rows are carried, for 14 line and stop pairs and 25 timetables (line, stop and direction), all from the 16 November versions. No other row moves, and no published field or `schema_version` changes.
- **Risk:** if TfL had in fact cut Tuesday to Thursday service, the carried schedule would overstate it until the next fetch. The journey counts on 30 November match the earlier generic schedules, so a rename is the likelier reading. Nothing caps how long a schedule is carried; the warning above is the alarm, and a later decision could turn a stale carry back into a gap. The fetch for these stops could later be made more frequent, which would shorten how long a carried schedule stands; that is not part of this change.

## Settled on 2026-11-18, with the detail

### D65. A prediction with no direction takes one where the boards show it

- **Entered:** 2026-11-18. **Class:** `never-default` (it changes how a board is formed). **Settled 2026-11-18 (owner):** accepted as implemented.
- **Context:** TfL lists many predictions with no direction. In W46, 79% of the Metropolitan's on Liverpool Street westbound platform 2 and 53% at King's Cross westbound had none. So did most at termini, and those of trains terminating at the stop. The inference keys a board on direction (D28), and the headways and vehicle passes leave a null direction out, so such trains were neither counted nor given an arrival.
- **Implemented** (`macros/fill_missing_direction.sql`; views `int_arrivals_directed` and `int_station_arrivals_directed`, which the inference now reads instead of the staging tables). A missing direction is taken, in order:
  1. from the same vehicle id's other sightings on the same request, stop, line and platform that UTC day, when they all list one direction. Only on the lines `seed_vehicle_id_lines` links by vehicle id (D27).
  2. from the platform, when of its predictions that day that list a direction, at least 95% (and at least 20) list the same one (`direction_fill_platform_share`, `direction_fill_min_predictions`). Not at a turnback, a stop that is the destination of any of the line's trains that day. One short-turned train turns the rule off at that stop for the day, which is conservative.
  - Never filled: a train terminating at the stop, or a prediction on "Platform Unknown".
  - Every lookup is per UTC day, so reruns give the same rows. `direction_source` records the rule.
- **Versions tried and dropped:**
  - Filling terminating trains pushed the Overground's trains-on-the-boards share from about 110% to 160–290%: an arriving train that reverses counted twice.
  - Filling from the platform at turnbacks pushed District outbound at Barking to 1.21 trains per timetabled train. Most direction-less predictions have no destination, so a train ending its trip there cannot be told from one passing through.
  - The vehicle rule on lines with unstable ids carries a direction across trains.
- **Parity:** the Python reference (`analysis/arrivals.py`) and the SQL inference now both start from the filled rows (`scripts/check_arrival_parity.py` reads `int_arrivals_directed`). The fill itself is checked by the dbt unit test `int_arrivals_directed_fills_a_missing_direction`, not by the reference. Parity on 12 Nov at Liverpool Street, King's Cross, Earl's Court and Barking, with the final rules: identical, 7,003 arrivals.
- **Cost:** the view reads its staging table up to four times (the predictions, the vehicle lookup, the turnbacks and the platform counts). The reading models' `dt` bounds reach every read: one day through `int_arrivals_directed` scans 19 MB, and one day through `int_station_arrivals_directed` scans 80 MB. All history since 4 November through `int_arrivals_directed` scans 227 MB, well under the 5 GB point at which D41 revisits the full rebuild. If the line feed's backfills near the 10 GiB workgroup cap, the per-day lookups can become a small incremental table.
- **Effect on W46:** small on its own. The Metropolitan's trains on the boards rise from 67.5% to 68.9%, and its excess wait falls from 3.76 to 3.17 minutes. Every other line moves by under a point. The big change is D66.

### D66. Trains run is measured at core and branch stations, not termini

- **Entered:** 2026-11-18. **Class:** `never-default` (a published metric's definition). **Settled 2026-11-18 (owner):** accepted as implemented.
- **Context:** trains on the boards (ADR-014) summed every measurement station, termini included.
  - At some termini TfL lists departing trains with no direction, so they never count: Uxbridge on the Metropolitan read 0.00 trains per timetabled train, Wimbledon on the District 0.01, Amersham 0.12.
  - At Overground termini arriving trains are listed on more than one platform, so they count over: Stratford on the Mildmay read 1.8, Richmond 2.3.
  - The line-week gate already leaves termini out for this reason (D33, D51). The published headline "Only 68% of the Metropolitan line's timetabled trains showed on TfL's arrival boards" was mostly this effect.
- **Implemented** (`fct_line_measured_daily`): `observed_trains` and `observed_hours_scheduled_trains` sum observed hours at core and branch stations only. A line with only termini (Liberty) has no trains-run share.
- **Effect on W46, trains on the boards before → after D65 and D66:**

  | Line | Before | After |
  | --- | --- | --- |
  | Metropolitan | 67.5% | 76.7% |
  | District | 68.1% | 74.0% |
  | Jubilee | 83.0% | 84.8% |
  | Piccadilly | 85.3% | 86.9% |
  | Bakerloo | 90.6% | 91.5% |
  | Northern | 62.0% | 63.8% |
  | Victoria, Central | 85.8%, 85.4% | 85.8%, 85.7% |
  | Mildmay | 108% | 86.4% |
  | Windrush | 121% | 99.1% |
  | Elizabeth line | 111% | 100.5% |
  | Weaver | 120% | 108.9% |
  | Lioness | 200% | 129.8% |
  | Liberty | 195% | none (termini only) |

  Excess wait, long gaps and the Honesty Gap do not use this measure. They move only through D65: the Metropolitan's excess wait goes from 3.76 to 3.17 minutes, and every other line's by under 0.1 minutes.
- **Station views:** `fct_station_weekly_measured.trains_on_boards_share` is per station and still includes termini, where it reads as above (Uxbridge about 0, Stratford about 1.8). Station publishing is switched off (`STATIONS_PUBLISH_ENABLED`). Before it is switched on, termini there should be withheld or labelled (done in D70: withheld). D65 also reaches the station views through `int_station_arrivals_directed`. On 17 Nov (from 12:38 UTC) it filled 133,576 of the line feed's 842,955 predictions with no direction (15.8%; 2.3% of all 5.78 million). The effect per station is not yet measured.
- **Alternatives:** keep termini and fill their directions (tried under D65, which over-counts at reversing termini); report termini separately.
- **Note:** past weeks are rewritten on the next run (D39), so W46's published figures will be restated.

### D1. Accept ADR-006 (poller reserved concurrency waits for the quota)

- **Context:** the poller runs unreserved because the account's concurrency quota is 10. The plan's reservation of 1 is the guarantee against overlap and runaway concurrency.
- This deviates from the plan and depends on a quota.
- **Default:** accept. Switch to `1` once the quota is granted.
- **Status 2026-11-15:** the only decision still open. ADR-006 stays proposed until the Lambda concurrency quota is granted; nothing published depends on it.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `never-default`.

## Settled on 2026-11-15, with the detail

The owner accepted every recommendation below on 2026-11-15; each section ends with its outcome. The table under "Settled" summarises them.

### D2. Accept ADR-007 (reference Lambda 1024 MB / 300 s)

- **Context:** the plan's 512 MB / 60 s is too small for the weekly reference fetch.
- The change is already deployed. It costs pennies a month, but it is a cost change and a deviation from the plan.
- **Default:** accept as written.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** ADR-007 accepted: the reference Lambda stays at 1024 MB / 300 s.

### D3. Accept ADR-008 (staging merges whole days on a row key)

- **Context:** the plan says staging is "incremental append". Append isn't idempotent, so staging merges on a key instead.
- That sets the grain of every staging model, and the metrics are built on those models.
- **Default:** accept as written.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** ADR-008 accepted: staging merges whole days on a row key.

### D4. Accept ADR-009 (CI roles trust immutable OIDC subjects)

- **Context:** the trust policy uses the prefix `repo:KarshVashi@41749592/mind-the-data@1442302649`. It has been live since #16, so accepting the ADR changes nothing deployed.
- It is an IAM trust boundary.
- **Default:** accept as written.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** ADR-009 accepted: CI roles trust immutable OIDC subjects.

### D5. Station budget: 50 or about 55

- **Context:** `config/stations.yaml` uses all 50 distinct stations, at 52 calls a minute.
- About 55 adds branch ends for 57 calls a minute, still well under the key's 500. It means changing the loader's cap, the comment in `stations.yaml` and PLAN 5.2/5.3.
- **Default:** stay at 50. Revisit in the week-one review with real coverage numbers.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `auto-apply`.
- **Settled 2026-11-15 (owner):** Stays at 50 stations; revisit with coverage numbers.

### D6. sqlfluff strictness

- **Context:** `.sqlfluff` runs every rule with the jinja templater, a 100-character line limit and explicit aliasing. Any violation fails `make check`.
- The open question was whether to relax any rules.
- **Default:** keep the current config. Exclude a rule only when it trips, with the reason in a comment.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `auto-apply`.
- **Settled 2026-11-15 (owner):** sqlfluff config kept as it is.

### D7. Plan checkbox while the plan stays local

- **Context:** the plan is local-only by the owner's choice, so no PR can tick its checkboxes, which the workflow asks for.
- The local copy currently lags: M1 and the H-steps are still unticked.
- **Default:** tick the local plan when each PR opens, and track progress in this repo through STATUS.md. PR "Why" sections name the milestone and task by id ("M2, task 6").
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `auto-apply`.
- **Settled 2026-11-15 (owner):** As written: the local plan is ticked, progress is tracked in STATUS.md.

### D8. Rebuild prod staging after #17

- **Context:** `transform-daily` ran in prod before #17. Then, arrivals and stop disruptions parsed as null-filled rows. A merge never deletes rows (ADR-008), so null-keyed rows may still sit beside the corrected ones.
- A `--full-refresh` rewrites the prod staging tables from raw.
- **Default:** check prod for null-keyed rows once AWS access is back. If any are found, run a full refresh in a one-off workflow run.
- **Now possible in CI:** `transform-daily` takes `full_refresh` and `select` on a manual run (runbook, "Full refresh in prod"), e.g. `-f full_refresh=true -f select='staging+'`, as the transform role.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `never-default` (data deletion).
- **Settled 2026-11-15 (owner):** Settled by the D45 full refresh of `stg_arrivals+`, which rewrites staging from raw (run on 2026-11-14).

### D9. dbt unit tests in prod builds

- **Context:** since #18, each daily prod `dbt build` creates and drops temporary Iceberg tables in the prod Glue database, one per unit test.
- The alternative is `--exclude-resource-type unit_test` in prod. CI has no warehouse access, so unit tests would then run only on manual dev builds. That gap is how the failures fixed in #18 went unnoticed.
- **Default:** keep running unit tests in prod until a dev unit-test workflow exists. That workflow needs an OIDC role, so it gets its own decision.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `auto-apply`.
- **Settled 2026-11-15 (owner):** Unit tests keep running in prod builds.

### D10. Pin dbt-athena to a minor version

- **Context:** `pyproject.toml` allows `dbt-athena-community>=1.9,<2`, and `uv.lock` resolves 1.11.1.
- The code lives in `dbt-athena`, also 1.11.1. #18 overrides its `resolve_table_type` macro and was checked against 1.11.1.
- **Default:** pin `dbt-athena-community>=1.11.1,<1.12`, and add `dbt-athena>=1.11.1,<1.12`. Upgrade in a deliberate PR that runs the dev unit tests.
- **Deadline:** 2026-11-10 12:00 UTC. **Class:** `auto-apply`.
- **Settled 2026-11-15 (owner):** Done: `dbt-athena-community` and `dbt-athena` are pinned to `>=1.11.1,<1.12` in `pyproject.toml`, with `uv.lock` consistent.

### D11. ADR-010: bind OIDC roles to specific workflows

- **Context:** ADR-010 and its first step merged in #22 and were applied on 2026-11-08: the observer and publish roles, and the plan role on `main`, are bound to their workflow files. The `new-roles` trust probe passed the same day.
- The autonomy bundle (Part 4) sets `enforce_workflow_binding` to `true`, so the plan (pull request), apply and transform roles are bound too. It takes effect only with your `make bootstrap-apply`.
- **Default:** none. Accept ADR-010, merge the bundle, apply, then run the `all-roles` probe and the role checks (runbook H6, step 5).
- **Deadline:** 2026-11-11 12:00 UTC (72 hours after the bundle opened). **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** ADR-010 accepted. The Terraform change is already in `infra/bootstrap` (`enforce_workflow_binding` defaults to `true`). It reaches AWS with the owner's `make bootstrap-apply`, then the `all-roles` probe (runbook H6, step 5).

### D12. Smoke test after each deploy invokes the poller

- **Context:** the deploy smoke test (autonomy bundle, Part 2) invokes the poller once after `apply`. Each deploy leaves one minute with two polls 20 to 40 s apart, the same overlap ADR-006 already allows. Later `int_` models must treat a minute as one or more polls.
- The alternative is to wait for the next scheduled object instead of invoking. It is slower and doesn't prove the deployed code runs on demand.
- **Default:** none: this touches metric semantics. Accept the extra poll, or ask for the wait-only check.
- **Deadline:** 2026-11-11 12:00 UTC. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Accepted: the extra poll after each deploy's smoke test stays.

### D13. Ops checks when the observer role can't be assumed

- **Context:** `ops-daily` and `ops-daytime` (Part 3) skip with a warning, and stay green, when the role can't be assumed. If the observer trust broke later, the checks would go quiet.
- **Default:** fail the job when the role variable is set but the role can't be assumed. A two-line follow-up.
- **Deadline:** 2026-11-11 12:00 UTC. **Class:** `auto-apply`.
- **Settled 2026-11-15 (owner):** Done: `ops-daily` and `ops-daytime` now fail, not skip green, when the observer role cannot be assumed.

### D14. Automerge allow-list

- **Context:** automerge (Part 3) is off until `AUTOMERGE_ENABLED` is `true`. Its allow-list is `transform/models/`, `tests/` and `docs/` (not `docs/adr/`). An auto-merged dbt model runs on `main` as the transform role, even after the binding in D11.
- The merge gate (Part 5, ADR-011) covers the same need with stricter checks: protected paths, the PR's own plan evidence and a pinned head. Automerge runs the gate's checks only in part, through its own allow-list.
- **Default:** none: it is a security boundary. The recommendation is to remove automerge in favour of the gate (a follow-up deleting `automerge.yml` and `ops/automerge.py`). The alternatives are to keep it off, or to turn it on with the list cut to `tests/` and `docs/`.
- **Deadline:** 2026-11-11 12:00 UTC. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Done: automerge is removed (`automerge.yml`, `ops/automerge.py`, its tests and docs). The merge gate stays.

### D15. ADR-011: the engineer may merge low-risk pull requests through the gate

- **Context:** `make merge PR=<n>` merges only when the gate returns ALLOW. The gate runs `main`'s copy of `scripts/merge_gate.py`, `src/mind_the_data/ops/merge_gate.py` and `config/merge_policy.yaml`. Protected paths, IAM, deletes and any unlisted Terraform type always need you. The accepted risks are listed in ADR-011.
- If you accept it, the local working rule "never merge PRs" changes to allow `make merge` only. Until then nobody runs `make merge`; `make merge-check` is a dry run and changes nothing.
- **Default:** none. Accept, reject, or accept with `transform/**` protected too.
- **Deadline:** 2026-11-11 12:00 UTC. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** ADR-011 accepted as written: `make merge` may merge low-risk PRs through the gate.

### M3 decisions (D16 to D24)

D19 and D22 were settled by the owner on 2026-11-14 and are under "Settled". These come from the M3 bundle (`feat/m3-line-minute-metrics`). D16 to D23 are metric definitions, each implemented behind a named seed or variable, so changing the answer is a seed edit and the next build (ADR-012 rebuilds every minute from the seeds). D23 and D24 also deviate from the plan, through ADR-013 and ADR-012. They entered on 2026-11-08, so the reminder date is 2026-11-11 15:00 UTC. All are `never-default`.

### D16. Service Closed (code 20) is weighted 0 and left out of the score

- **Context:** the plan has no weight for code 20. TfL sends it every night, roughly 01:15 to 04:15, and the week-one data has it on every line. With no seed row, `assert_line_status_codes_are_weighted` would fail every build.
- **Implemented:** `severity_weights.csv` code 20, weight 0, `is_service_closed = true`, `source = decision_d16`. A Service Closed minute inside scheduled hours (about 25 line-minutes a day, all at the edges of the hours seed) is counted in `service_closed_minutes` and left out of the numerator and denominator, like engineering works.
- **Alternatives:** count it as an in-service minute at weight 0 (it then reads as good service); weight it like Suspended (8), which would punish the edges of the hours seed; treat it as missing.
- **Other codes** TfL lists in `Line/Meta/Severity` (1 and 11 to 19) have not appeared and are left out on purpose, so the first one fails a test and comes back here.
- **Default:** none. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Accepted: Service Closed weighs 0 and is left out of the score.

### D17. Scheduled hours: timetables for 13 lines, estimates for 7

- **Context:** M3 needs fixed hours per line and day type. TfL timetables (`stg_timetable`, recorded 2026-11-05) cover the 11 Tube lines, DLR and Trams: the seed uses the first and last departures at the measurement stations, rounded out to 5 minutes, including Night Tube on Friday and Saturday. TfL returns 404 for Elizabeth line and Overground timetables.
- **Implemented:** `line_operating_hours.csv`. Elizabeth line and Overground use 05:30 to 00:30 (Sunday 07:30 to 00:00), cut back for Liberty (22:10) and Suffragette (00:00) where boards showed earlier last trains. Rows carry `source = estimate_2026_11_08`. Waterloo & City has no weekend hours, as its timetable has none. Public holidays use the calendar day; Overground night services are not modelled.
- **Alternatives:** hours from published TfL first/last train pages for the 7 lines; hours inferred from arrival boards (noisy: boards show predictions from 03:00); a public-holiday seed.
- **Default:** none. Confirm or supply hours for the 7 estimated lines.
- **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Accepted: the estimates for the 7 lines stand until TfL hours are supplied.

### D18. Incidents and recovery

- **Context:** PLAN 6.2 says an incident starts when a line leaves Good Service for an unplanned severity, ends when it returns, and gaps under 5 minutes merge. It doesn't say how missing minutes, closures or the end of service affect that, or what "recovery" measures.
- **Implemented** (`int_incidents`, var `incident_merge_gap_minutes: 5`):
  - an incident minute is a scored minute whose worst status is unplanned with a weight above 0;
  - every other observed minute is quiet, including minutes outside service hours, planned statuses and closures;
  - missing minutes are bridged: no data neither starts nor ends an incident;
  - incident minutes separated by fewer than 5 quiet minutes merge;
  - an incident belongs to the London date and week it starts in;
  - recovery = minutes from the first to the last incident minute of a closed incident; open incidents have no recovery yet and are left out of the median.
- **Also depends on it:** the Recovery Time table (D59) is built on this draft and is published labelled `provisional_d18`. D18 was accepted on 2026-11-15 as a first definition and the label stays (D59) until a full month of incidents has been reviewed.
- **Alternatives:** let a long poller gap end an incident; measure recovery to the first Good Service minute specifically; count incidents in every day they touch.
- **Default:** none. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Accepted: the draft definition of an incident and of recovery.

### D20. Ranking ties and unranked lines

- **Context:** the plan doesn't say how ties are broken or whether provisional lines are ranked.
- **Implemented:** rank by Disruption Index ascending; ties go to the higher Good Service %; lines still equal share a rank. Lines with no scored minutes are unranked. Provisional line-weeks (completeness under `provisional_completeness: 0.9`) are ranked and flagged. Since D22 was settled (2026-11-14), a line that ran under half its scheduled minutes because of engineering works is also unranked.
- **Alternatives:** leave provisional lines unranked; break ties by fewer incidents.
- **Default:** none. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Accepted (ADR-013 part).

### D21. Time bands follow the London calendar day

- **Context:** PLAN 7.1 says weekday peaks weigh 2, other weekday service 1, weekends and Night Tube 0.75.
- **Implemented:** the band comes from the London calendar date and time of the minute (`time_bands.csv`, `day_types.csv`). So Night Tube minutes, which all fall on Saturday and Sunday mornings, are 0.75, and the 00:00 to 00:30 tail of Friday's normal service counts as weekend. The tail of Sunday's service after midnight counts as Monday, weekday off-peak (1).
- **Alternative:** band by service day, so Friday's late-night tail stays weekday.
- **Default:** none. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Accepted (ADR-013 part).

### D23. Which entries describe a minute

- **Context:** ADR-004 reads the latest successful poll in the minute. Polls per minute can be more than one (post-deploy smoke test, ADR-006). ADR-013 (proposed) amends ADR-004's rules 1 and 4.
- **Implemented:** the latest successful poll in the minute that lists the line. An entry counts if it has no validity period or one overlapping the minute. TfL sometimes keeps listing a planned status a minute after its period ends, with no other entry for the line; that minute is missing (`missing_reason = no_current_entry`, 1 to 5 line-minutes a day).
- **Alternatives:** read only the very latest poll, so a later poll that omits a line makes the minute missing; keep a just-expired entry as current.
- **Default:** none. Accept or reject ADR-013. **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** Accepted (ADR-013 part). ADR-013 is accepted.

### D24. Declared-view intermediate models rebuild in full

- **Context:** PLAN 6.1 lists intermediate models as incremental merges. A status run or an incident can start before any incremental window, and the minute model applies seeds that D16 to D22 expect to change. A windowed merge would split runs and leave older weeks on old definitions, silently.
- **Implemented:** `int_line_minute_status`, `int_status_intervals`, `int_incidents`, `dim_service_hours` and the marts are Iceberg tables rebuilt from `raw_start_date` each run. The M4 bundle adds `int_scheduled_headways` on the same terms: it applies the seeds of D33 and reads only the weekly timetables. Staging stays incremental. The cost is a few hundred MB scanned a year at most. See ADR-012 (proposed).
- **Default:** none: it deviates from the plan. Accept ADR-012, or ask for a seed-free incremental layer under a table that applies the seeds.
- **Class:** `never-default`.
- **Settled 2026-11-15 (owner):** ADR-012 accepted: the declared and measured models rebuild in full; revisit when a run scans about 5 GB.

### M4 decisions (D25 to D34, D40 to D45)

These come from the M4 work in the M4/M5 bundle. They are readings of PLAN 7.2 and 7.3 where the plan is ambiguous. Each is implemented as the most conservative reading available: missing data is never read as either good or bad service, and where the boards are ambiguous the error should not create a long gap that did not happen. Where a reading still carries a bias, the decision names it. They entered on 2026-11-08, so the reminder date is 2026-11-11 18:00 UTC. All are `never-default` (metric semantics). Several depend on the week-one data review (due from 2026-11-11). Those carry a recommendation to revisit once the review is in.

### D25. What counts as a duplicate prediction

- **Context:** PLAN 7.2 says to collapse duplicate predictions with different ids but "near-identical" `expected_arrival`, without a threshold.
- **Implemented** (`analysis/arrivals.py`, `duplicate_tolerance_seconds = 15`): within one board (station request, platform, direction) in one poll, predictions are ordered by expected arrival, then id. A prediction within 15 s of the row before it is dropped, and the earliest is kept. The comparison is with the previous row, not the previous kept row, so SQL can do it with `lag`.
- **Alternatives:** use the 45 s matching tolerance (two trains cannot share a platform 45 s apart, but that also merges real close pairs at platforms that serve two routes); keep the duplicate with the smallest `time_to_station`.
- **Recommendation:** keep 15 s until the review measures how far apart real duplicates sit.
- **Week-one review (2026-11-08):** keep 15 s and add a same-destination condition (Central close pairs are 93% two trains). **Code now:** 15 s, no destination condition, in both the reference and `int_inferred_arrivals`. It makes no difference on the Victoria line.
- **Settled 2026-11-15 (owner):** Accepted: the 15 s duplicate window. A same-destination condition (the review's ask) is a later refinement; no code now.

### D26. How sightings link, when a train has arrived, and the held-train bias

- **Context:** PLAN 7.2 rule 2 says a train has arrived when it is within 120 s in poll *t* and absent in *t+1*, "or shows `time_to_station` = 0". Rule 1 links sightings whose expected arrivals are within 45 s across consecutive polls. TfL's `expected_arrival` is its timestamp plus `time_to_station`, so a train that is not moving pushes its expected arrival on by about a minute every minute, and the literal 45 s rule cannot follow it.
- **Implemented** (`analysis/arrivals.py`):
  - Links are mutual nearest pairs between a station's consecutive successful polls. That keeps them one to one and computable in SQL without recursion.
  - A moving link is the plan's rule: expected arrivals within 45 s.
  - A standing link is an addition to the plan, for a train at the platform. It applies when the later sighting shows 0 s, the earlier at most 45 s, and the expected arrival moved by the poll gap give or take 45 s. It ranks after every moving link. Without it, a train standing at 0 s for two polls counted twice.
  - A train held short of the platform is not linked this way. Tried on real boards, a standing link at any time to station merged consecutive trains: at Oxford Circus the next train regularly shows, a poll later, the time to station the previous one had. Victoria inbound fell to 24 an hour at peak against 36 scheduled.
  - A train's last sighting is an arrival if the station's next successful poll exists and the sighting is at most 120 s out, or if no later poll exists and it shows 0 s. The arrival time is that sighting's expected arrival, the plan's rule 3. For a train that stood at the platform, that is the last poll it was seen there, up to its dwell after it arrived.
  - Two arrivals on one board within 45 s are one train that dropped off the board for a poll (flicker), and the later is kept.
- **Known bias:** a train held short of the platform for several polls counts once per poll while it is within 120 s. That puts short headways into exactly the delays the measured view exists to catch, and hides long gaps. It is a bias against showing delays, not a safe side.
- **Real data** (2026-11-05, Victoria line at Oxford Circus and King's Cross, both directions, against about 36 scheduled an hour at peak and 26 to 27 at midday):

  | Linking | Arrivals | Notes |
  | --- | --- | --- |
  | Plan-literal | 2,225 | |
  | As implemented | 2,147 | The flicker rule removes 78. King's Cross inbound shows 42 to 43 an hour at peak, which is 119%. |
  | By `vehicle_id` (D27) | 1,838 | About 30 to 32 an hour at peak and 22 to 24 at midday, 85% to 90% of the timetable. |

  The boards also give `expected_arrival` in 30 s steps from a timestamp about 40 s older than the poll.
- **Alternatives:**
  - link on order, since trains cannot overtake on one platform;
  - link held trains when vehicle ids agree only (D27);
  - cap the arrival time at the first 0 s sighting, which needs the whole chain and is not set-based.
- **Recommendation:** use vehicle-id linking on the Tube lines where the review finds ids stable. It removes the held-train bias. Settle the rest after the review measures expected-arrival drift in the last 120 s.
- **Week-one review (2026-11-08):** keep the mutual-nearest and standing links, link by vehicle id on enabled lines, and read time to go from the poll (D40). Keep the 45 s collapse and 60 s polling (ADR-002).
- **Code now (2026-11-09):** the review's recommendation, in the reference and in `int_inferred_arrivals`: vehicle-id linking on the lines `seed_vehicle_id_lines` enables (Victoria only, D27), time to go from the poll (D40), the 45 s rules unchanged. Pending the owner.
- **Settled 2026-11-15 (owner):** Accepted, with D27.

### D27. Which lines link sightings by vehicle id

- **Context:** PLAN 7.2 rule 1 uses `vehicle_id` "where it is stable", which is a week-one review question.
- **Implemented:** `InferenceParams.vehicle_id_lines` is empty, so every line uses the expected-arrival rule until the review names lines. On a listed line, two sightings with vehicle ids link only if the ids match and the expected arrival moved by no more than the poll gap plus 45 s. Without that bound, a placeholder id shared by several trains would chain them. Sightings without an id fall back to expected arrival. DLR boards send no vehicle id at all.
- **Alternatives:** trust vehicle ids on all Tube lines now, since the D26 figures suggest they are stable on the Victoria line.
- **Recommendation:** fill the list from the review, line by line.
- **Week-one review (2026-11-08):** Victoria now; Northern, Jubilee, Piccadilly, Central, Bakerloo, District, Hammersmith & City, Circle and Metropolitan after the Monday 9 November check; Elizabeth and Overground (trip ids) can switch on; not DLR, Waterloo & City or tram.
- **Code now (2026-11-09):** `seed_vehicle_id_lines` enables **Victoria only**, every row `decision_status = pending_owner_d26_d27`, with the review's advice per line in `review_recommendation`. To change a line, flip `link_by_vehicle_id` and rebuild. Placeholder ids `000` and `001` count as no id (var `placeholder_vehicle_ids`, and `InferenceParams.placeholder_vehicle_ids` in the reference).
- **Recheck (2026-11-13, [gate recheck](data-quality/2026-11-12-gate-recheck.md)):** ids are stable on Bakerloo, Central, Circle, Hammersmith & City, Jubilee, Metropolitan, Northern and Piccadilly; District is not (78.5% followed from Victoria to Earl's Court). Under the ADR-014 gate (D46) the unlinked lines' failing hours are almost all above 120%, the held-train double count linking removes; Piccadilly (74.1%) and Metropolitan (75.5%) are the two lines under 80%. **Recommendation:** link the eight lines. Still Victoria only until the owner answers.
- **Settled 2026-11-15 (owner):** Accepted: the eight lines (Bakerloo, Central, Circle, Hammersmith & City, Jubilee, Metropolitan, Northern, Piccadilly) link by vehicle id with Victoria; District stays out. `seed_vehicle_id_lines` is updated. Circle and Hammersmith & City stay withheld by D52.

### D28. A board is a platform, and absence needs a successful poll

- **Context:** the plan says "for each platform and direction" and "absent in poll *t+1*", but not what a failed poll means.
- **Implemented:**
  - A board is (station request, NaPTAN id, line, platform name, direction). A null direction is its own board, which is common on Overground boards.
  - "Next poll" is the station's next successful arrivals poll. A failed poll neither confirms nor denies an arrival.
  - Each arrival carries `confirmed_at`, so a headway that spans a collection gap can be dropped in `int_headways` rather than read as a long gap.
  - After a lost poll, a train last seen 45 to 120 s out and next seen standing at the platform has two sightings neither link joins. It counts twice unless the flicker rule merges them.
  - A train that moves platform mid-approach ends on the first platform. If it is within 120 s there, it counts as an arrival there too: a double count.
  - Arrivals at the end of the input are provisional (a 0 s sighting at the last poll can link onward later). So an incremental `int_inferred_arrivals` must read at least one poll past the window it writes, and the oracle comparison must give both sides the same input.
- **Alternatives:** follow trains per station and direction, across platforms.
- **Recommendation:** keep it, and count platform changes in the review.
- **Week-one review (2026-11-08):** keep the platform as the board at core stations (2% change platform), but pool platforms by vehicle id for Metropolitan and District (14% and 6.5%). **Code now:** platform boards on every line; the pooling is not built, since neither line links by vehicle id yet. Headways pool platforms per station and direction (D29).
- **Settled 2026-11-15 (owner):** Accepted.

### D29. Scheduled service is per station and direction, not per platform

- **Context:** PLAN 7.3 compares headways "at a platform and direction" with `int_scheduled_headways` "for that line, station, direction". TfL timetables have no platforms. At Earl's Court, the District inbound timetable lists two departures in the same minute 21 times on weekdays, one per eastbound platform.
- **Implemented:** `int_scheduled_headways` is per station and direction, pooling every timetable route.
- **Consequence for `int_headways` (not built yet):** pool a station-direction's platforms before forming headways. Per-platform headways at a two-platform station would read as about twice the scheduled ones, and become false long gaps.
- **Alternatives:** split scheduled departures across platforms using board history.
- **Recommendation:** pool, as implemented.
- **Settled 2026-11-15 (owner):** Accepted.

### D30. Which hour a gap belongs to, and service-day hours

- **Context:** PLAN 7.3 uses headways "in the hour" without saying which end of a gap sets the hour.
- **Implemented:**
  - A gap belongs to the hour of the departure that ends it, which is the train a waiting passenger boards. `int_headways` must use the same rule.
  - Hours are TfL's service-day clock (0 to 27). Hour 24 and later are the next calendar morning (`london_hour`, `is_next_calendar_day`).
  - Gaps are not formed across schedules: Friday's last Night Tube train and Saturday's first are in different schedules.
  - The sums of gaps and squared gaps are kept, so `int_headways` can add Friday hour 27 and Saturday hour 3, which fall in the same London hour.
- **Alternatives:** split a gap across the hours it spans; give it to the hour it starts in.
- **Recommendation:** keep it.
- **Settled 2026-11-15 (owner):** Accepted.

### D31. Two departures in one minute both count

- **Context:** TfL gives departure times to the minute. In the 2026-11-05 fetch, 127 journeys share their minute with another journey of the same route at the same station and direction, across all schedules. They are on the Jubilee, District, Victoria and Waterloo & City lines and the tram.
- At DLR Canning Town, each departure of route 1 is also listed in route 2 at the same minute (120 inbound on weekdays). That could be one train listed twice, or the Stratford International and Bank services leaving their two platforms together.
- **Implemented:** every listed journey counts, entered as a 0-minute gap. A 0 gap adds nothing to the sums in the average-wait formula, but it adds a scheduled train.
- If the Canning Town pairs are duplicates, scheduled trains there are overstated by about half. The quality gate would then exclude those hours rather than score them.
- **Alternatives:** collapse same-minute departures listed under different routes.
- **Recommendation:** decide Canning Town from its boards in the review. DLR boards there carry no vehicle ids and few predictions (see open questions in STATUS.md).
- **Settled 2026-11-15 (owner):** Accepted.

### D32. Timetable versions

- **Context:** the plan doesn't say which weekly timetable applies to which days.
- **Implemented:** the latest fetch of each UTC day is a version, valid from that date until the next version's date. The first version also covers the days collected before it (data starts 2026-11-01, the first fetch was 2026-11-05).
- If a later fetch fails, the last good version stays in force; `timetable_fetched_at` shows its age.
- **Alternatives:** use only the latest timetable for all history (a December timetable change would then rewrite November); treat a failed week as no timetable (unmeasured).
- **Recommendation:** keep it.
- **Settled 2026-11-15 (owner):** Accepted.

### D33. Fallback frequencies for the Elizabeth line and the Overground

- **Context:** TfL returns 404 for every Elizabeth line and Overground timetable request: 46 station-directions across 7 lines, the same set as D17.
- **Implemented:** `seed_line_frequencies` holds per-station trains per hour for those 23 stations, 33 station-directions in all. A terminus has only the direction its board labels trains with (for example Watford Junction `inbound` and Euston `outbound`); the others have `both`. Barking Riverside's direction is assumed, since its board showed no Suffragette trains during the closure. There are weekday peak (07:00 to 10:00, 16:00 to 19:00) and off-peak values, and Saturday and Sunday values, all `source = estimate_2026_11_08` and flagged `is_fallback`.
  - Values come from published service patterns. At mid-line stations they were checked against inferred arrivals on 2026-11-05 (vehicle-id linking). For example, Tottenham Court Road showed about 24 an hour per direction at peak and about 16 off-peak; Romford about 12 and 8; Canada Water about 16.
  - Where the two sources disagreed, the lower figure was used. A lower scheduled frequency means a longer scheduled headway, so service is never judged against a timetable busier than the real one.
  - Terminus boards over-count badly (for example, Watford Junction showed 41 at 21:00 against 3 an hour), so they were not used.
  - Only whole hours inside `line_operating_hours` are covered. A station-direction takes the fallback only if no fetch ever returned a timetable for it, so a direction TfL starts serving moves to its timetable.
- **Not covered by the fallback:**
  - Tube termini in the direction TfL returns 404 for. Trains end there, so there is nothing to wait for.
  - Tram at New Addington (both directions) and East Croydon inbound, which also return 404 while the rest of the tram timetable works. They stay unscheduled and unmeasured.
- **Caveat:** the fallback lines' quality gate compares boards with estimates partly checked against the same boards. A pass for these lines is weak evidence.
- **Alternatives:** take frequencies from TfL's published working timetables; leave these lines out of the measured view until real timetables exist; add tram rows.
- **Recommendation:** confirm or replace the 23 stations' values (owner). Report the fallback lines separately in the M4 acceptance figure.
- **Settled 2026-11-15 (owner):** Accepted.

### D34. Scheduled headway for long gaps when gaps are uneven

- **Context:** PLAN 7.3 counts a long gap when a headway exceeds 2 x the scheduled headway, but the scheduled headway is ambiguous when an hour's gaps are uneven. On weekdays at 12:00, Victoria at Oxford Circus has a mean of 134 s and a longest gap of 180 s.
- **Implemented here:** `int_scheduled_headways` exposes both `mean_headway_seconds` and `max_headway_seconds`; `int_headways` will choose.
- **Recommendation for `int_headways`:** use the longest scheduled gap in the hour. Then a long gap is one that no scheduled gap that hour comes near, which is the conservative reading for the Honesty Gap headline.
- **Alternative:** the mean, which flags more gaps.
- **Settled 2026-11-15 (owner):** Accepted.

### M5 decisions (D35 to D39)

These come from the M5 publish work in the M4/M5 bundle. D35 to D38 entered on 2026-11-08, so the reminder date is 2026-11-11 22:00 UTC; D39 entered on 2026-11-09, reminder 2026-11-12 22:00 UTC. All are `never-default`. D35, D37 and D38 are listed in every published file's `open_decisions`. D36 was settled by the owner on 2026-11-14 and is under "Settled".

### D35. Mark lines scored on a small share of their hours as provisional

- **Context:** a line with long closures is scored only on the minutes left, and delays on top of a part closure stay in while the Good Service around them drops out. For 4 to 8 November, Suffragette had 94% of its scheduled minutes under closures and was ranked last on 5 scored hours; Tram had 42% and Mildmay 36%.
- **Implemented:** display only. A line with at least 25% of its scheduled minutes under closures (`CLOSURE_SHARE_PROVISIONAL` in `src/mind_the_data/publish/league.py`) gets a provisional marker on the cards, in the JSON (`provisional_reasons`, code `mostly_engineering_works`, decision `D35`) and in the numbers sheet. Its rank is unchanged (D20). A provisional line is never named in the insight line (D38), so this threshold also decides which line the headline can name.
- **With D22 settled (2026-11-14):** the two rules nest and do not contradict each other. Under 25% closed: ranked, no marker. 25% to 50%: ranked and provisional (this decision). Over 50%: not ranked, shown as "Not ranked: engineering works" (D22); the card does not add the provisional mark to such a row, since its own note already says why. Suffragette (94%) is now unranked; Tram (42%) and Mildmay (36%) stay ranked and marked. D35 is kept as it was; only its `decisions` list drops `D22`, which is no longer open.
- **Alternatives:** a different threshold; drop the marker now that D22 unranks the worst cases.
- **Default:** none. **Class:** `never-default` (metric semantics and publishing).
- **Settled 2026-11-15 (owner):** Accepted.

### D37. Typical bad hours on each line page

- **Context:** PLAN 8 names "typical bad hours" in `lines/{line_id}.json` without defining them.
- **Implemented:** the London hours of day with the highest share of scored minutes that carried a weight above 0, over the line's whole history, unweighted by time band; at most three, worst first, ties to the earlier hour. An hour needs at least 300 scored minutes (`MIN_BAD_HOUR_SCORED_MINUTES` in `documents.py`), so one disrupted quarter-hour on a mostly closed line is not called a pattern. Planned Reduced Service counts as disrupted (D22).
- **Alternatives:** weight by time band or severity; count only unplanned statuses; a rolling window (the last 12 weeks) instead of the whole history, which also bounds the scan as data grows.
- **Default:** none. **Class:** `never-default` (metric semantics).
- **Settled 2026-11-15 (owner):** Accepted.

### D38. The share card's insight line

- **Context:** M5 fills the insight line from the week's biggest Honesty Gap, which needs M4.
- **Implemented:** the most Honesty Gap hours when any published line has some, worded "showed Good Service for N hours in which its trains ran with long gaps"; otherwise, since the measured view is published (D42), the lowest trains-run share under 95%, worded "Only X% of the line's timetabled trains showed on TfL's arrival boards"; otherwise the lowest Good Service % among lines that are not provisional, worded "showed Good Service for only X% of its scored service time" (scored time leaves out closures, Service Closed and missing minutes). A provisional line is never named, and a weak-evidence line (D53) is never named for a measured headline. With nothing to name, the card shows a neutral line.
- **Alternatives:** the highest Disruption Index; the longest incident; write the insight by hand for each post.
- **Default:** none. **Class:** `never-default` (publishing and metric wording).
- **Settled 2026-11-15 (owner):** Accepted; D54 overrides it for the Honesty Gap.

### D39. Rewrite every archived week on each publish

- **Context:** the website needs an archive index (`meta/index.json`, see `docs/site-integration.md`). `lines/{line_id}.json` is already rebuilt from the current marts on every run, so a league file written once and never touched again would drift from the line pages after any metric change or backfill.
- **Implemented:** each export run writes `league/{iso_week}.json` for every complete week with observed data, `league/latest.json` for the newest complete week (whichever week was asked for), and `meta/index.json` listing exactly those weeks and the line files. Past weeks therefore always show the current methodology; `generated_at` and `git_sha` say which. Share cards are still rendered only for the week asked for, so a card is a record of what was posted.
- **Alternatives:** write each week once and freeze it (the archive then shows the methodology of its day, and the index must be built from an R2 listing at upload time); freeze weeks only after D16 to D23 are settled.
- **Default:** none. **Class:** `never-default` (publishing).
- **Settled 2026-11-15 (owner):** Accepted: every archived week is rewritten on each publish.

### M4 decisions, continued (D40 to D45)

These came out of the week-one review and the measured-view review, after D35 to D39 had been taken by the M5 work. They entered on 2026-11-09, so the reminder date is 2026-11-12 18:00 UTC. All are `never-default`. D42 and D44 were settled by the owner on 2026-11-14 and are under "Settled".

### D40. Time to go is read from the poll, not TfL's `time_to_station`

- **Context:** the week-one review (Q4) found `time_to_station` counts from the prediction's own timestamp, about 40 s before the poll, and repeats between polls. A train whose last sighting shows 121 s can be 16 s from the platform, so the 120 s arrival rule dropped it.
- **Implemented:** every time-to-go rule (the 120 s threshold, "shows 0", the standing link) reads `expected_arrival - polled_at` in whole seconds, truncated as Athena's `date_diff` does and floored at 0. TfL's figure stays on the output as `last_time_to_station`. On the Victoria check this is the review's variant C (+2.7 points over variant B).
- **Alternatives:** keep `time_to_station` and raise the threshold to 180 s (variant B gains 2.5 points).
- **Class:** `never-default` (metric semantics). **Recommendation:** keep.
- **Settled 2026-11-15 (owner):** Accepted.

### D41. Measured-view models rebuild in full

- **Context:** PLAN 6.1 makes intermediate models incremental merges. An inferred arrival depends only on its poll and the station's next one, but an arrival at the end of the data is provisional, and a merge cannot remove one that a later poll turns into a moving train.
- **Implemented:** `int_inferred_arrivals`, `int_headways` and `int_measured_hours` are tables rebuilt each run, as D24 did for the declared view (ADR-012, proposed). On dev, `int_inferred_arrivals` builds in about 20 s from five days of staging.
- **Cost:** the build reads ten columns of `stg_arrivals` over all history, about 1.4 million rows a day; a year is about 0.5 billion rows. Once the scan passes about 5 GB a run, switch to an incremental merge that rewrites whole days and trims the last 30 minutes of each run.
- **Class:** `never-default` (deviates from the plan). **Recommendation:** accept for now, revisit in M7.
- **Settled 2026-11-15 (owner):** Accepted with D24 (ADR-012).

### D43. Lines that are not measured

- **Context:** the week-one review found four lines that cannot be measured as things stand.
- **Implemented:** `seed_measured_lines` sets `is_measured = false` for the DLR (no vehicle ids, minute-quantised estimates, 30% to 135% of the timetable), the tram (closures and unscheduled directions), Waterloo & City (both stations are termini) and the Suffragette line (closed at both stations during the review). `fct_line_weekly` shows them as `not_measured` with no measured numbers or rank. Every row is `pending_owner`; flip the flag and rebuild to change one.
- **Alternatives:** measure the DLR at Canning Town only; keep the tram and Suffragette in once their closures end (after 10 November).
- **Class:** `never-default` (metric semantics, publishing). **Recommendation:** keep until the review is re-run on fixed staging and after the closures.
- **Settled 2026-11-15 (owner):** Accepted; revisit after the closures.

### D45. `stg_arrivals` keys on the prediction, and prod needs a full refresh

- **Context:** the week-one review (Q5) found `stg_arrivals` keyed on `(poll_id, request_path, prediction_id)`. TfL's id is not unique on a board: every DLR prediction at a station shares one id, and a train that terminates and leaves again keeps its id on two platforms. On 6 November staging dropped 83.7% of DLR rows and up to 38% at Tube termini. This is a bug fix to merged M2 staging.
- **Implemented:** the key adds line, stop, platform, direction, vehicle, destination and expected arrival. On dev, 6 November goes from 1,250,353 to 1,444,004 rows against 1,444,816 raw (the 812 left are the same prediction listed twice). `assert_staged_arrivals_match_raw` fails when staged rows differ from the distinct raw predictions of any line-day, either way: fewer means a key narrower than a prediction, more means rows left by an older key. TfL does list one prediction twice (8% of Piccadilly rows overnight), so raw rows are not compared one for one.
- **Prod:** the merge key changed, so an incremental run would keep the old rows beside the new ones for the days it rereads, and older days stay short. Prod needs `dbt build --full-refresh --select stg_arrivals+` once after merge (owner step in STATUS.md). The dev table was rebuilt this way. Since M7 this runs in CI: `gh workflow run transform-daily.yml --ref main -f full_refresh=true -f select='stg_arrivals+'`.
- **Class:** `never-default` (data rewrite). **Recommendation:** accept, and run the full refresh straight after merge.
- **Settled 2026-11-15 (owner):** Done: the new key was accepted, the prod full refresh of `stg_arrivals+` ran on 2026-11-14, and `transform-daily` has passed since, including 493 of 493 on 2026-11-15.

### Measured-view publishing decisions (D51 to D54)

These come from publishing the measured view after the owner settled D42 on 2026-11-14 (`feat/collate-a-measured`). D54 came from the owner's review of the bundle the same day. They entered on 2026-11-14, so the reminder date is 2026-11-17 18:00 UTC. All are `never-default` (metric semantics, publishing) and are listed in every published file's `open_decisions`. D42, D44, D46 and D47 to D50 were settled by the owner the same day and are under "Settled".

### D51. A line-week's own gate decides whether its measured numbers are published

- **Context:** D42 publishes the measured view "once the gate passes". The M4 gate is one figure over all core-station Tube hours; it does not say whether a given line's week can be trusted. On 9 to 14 November the Tube lines' core hours pass at 75% to 98%, the Lioness line's at 42%.
- **Implemented** (`fct_line_measured_daily`, `fct_line_weekly_measured.measured_withheld_reason`, mirrored in `publish/league.py`): the build-wide limit, applied to each line-week. Its judged hours at core and branch stations (termini over-count, D33) must have at most `gate_max_out_of_band_share` (30%) out of band, and at least `min_measured_share` (50%) of its scheduled station-direction-hours must be measured (D42's existing rule). Otherwise the line-week's measured fields are `null` with a reason: `no_measured_hours`, `gate_not_judged` (no core or branch station, the Liberty line), `gate_failed` or `too_few_measured_hours`. A custom window sums the daily figures and applies the same rules. Experienced Reliability ranks only published line-weeks.
- **Result, 9 to 14 November:** published for Bakerloo, Central, District, Jubilee, Metropolitan, Piccadilly, Victoria, the Elizabeth line and Weaver; withheld for Lioness (`gate_failed`), Mildmay, Northern and Windrush (`too_few_measured_hours`) and Liberty (`gate_not_judged`).
- **Alternatives:** the M4 acceptance's 80% per line (Piccadilly and Metropolitan, at 76% and 75%, would be withheld); judge the line on all its stations, termini included (Central 70%, Northern 57%); no per-line gate.
- **Class:** `never-default`. **Recommendation:** accept.
- **Settled 2026-11-15 (owner):** Accepted: each line-week's own gate decides.

### D52. Circle and Hammersmith & City: the whole measured view is withheld until the split

- **Context:** ADR-014 withheld both lines' trains-run share because the boards on the shared section file every westbound train under Hammersmith & City. The same misfiling halves Hammersmith & City's westbound headways there (its excess wait reads low and its long gaps disappear) and leaves the Circle with no westbound trains at three of its four stations.
- **Implemented:** var `measured_view_withheld_lines: ["circle", "hammersmith-city"]` (`MEASURED_VIEW_WITHHELD_LINES` in `publish/league.py`); both lines show `measured_withheld_reason: shared_section_misfiled`. `trains_run_withheld_lines` stays, so if the view is ever shown before the split, trains run stays withheld. The split by vehicle-id history (ADR-014, decision 4) is not built: it needs cross-station state in both the Python reference and `int_inferred_arrivals`, with new parity fixtures from the shared section.
- **Alternatives:** publish the Circle, whose misfiled hours have no trains on the boards and drop out of the gate, so its numbers rest on eastbound and Victoria only; publish both with a flag.
- **Class:** `never-default`. **Recommendation:** accept until the split lands.
- **Settled 2026-11-15 (owner):** Accepted: Circle and Hammersmith & City stay withheld until the vehicle-id split.

### D53. Weak-evidence lines are shown but not ranked on Experienced Reliability

- **Context:** the Elizabeth line and the Overground are measured against fallback frequencies (D33), set to the lower of two estimates, so their scheduled waits are long and their excess wait reads low. On 2 to 8 November the Elizabeth line would have ranked first; its trains-run share was 1.20, more trains on the boards than the estimate.
- **Implemented:** a line-week with any measured hour on fallback frequencies (today only the Elizabeth line and the Overground; a Tube station-direction TfL stopped publishing a timetable for would trigger it too) has `is_weak_evidence` (`fct_line_weekly_measured`, and in the published `measured` object). Its numbers are published when its gate passes (D51), but it gets no `experienced_rank`, and the card's insight line never names it for a measured headline (D38).
- **Alternatives:** rank them with the flag; withhold them until real timetables exist.
- **Class:** `never-default`. **Recommendation:** accept.
- **Settled 2026-11-15 (owner):** Accepted: weak-evidence lines are shown, not ranked.

### D54. The share card's insight line leaves out the Honesty Gap for now

- **Context:** D38 put the most Honesty Gap hours first on the card once the measured view was published. ADR-014's open item 2 is unanswered: if the boards leave out trains that ran, hours pass the gate with gaps that exist only on the boards, and those long gaps feed the Honesty Gap. A card is the most shared form of the numbers and carries no caveat.
- **Implemented** (owner-directed default, `publish/insight.py`): `HONESTY_GAP_HEADLINE = False`. The insight is the lowest trains run against the timetable on a line that is neither provisional nor weak evidence, when under 95% (unchanged from D38), then the declared fallback, the lowest Good Service % among ranked lines. Neither Honesty Gap hours nor long-gap counts reach the card. The Honesty Gap stays in the league and line files, with its caveat beside it (`docs/site-integration.md`). Setting the constant to `True` restores D38's order; `pick_insight(..., honesty_gap_headline=True)` is tested.
- **Result (dev build, 14 November):** on 4 to 10 November the card reads "Only 68% of the District line's timetabled trains showed on TfL's arrival boards.", and on 9 to 13 November "Only 67% of ...". Under D38's order both would have led with a Honesty Gap count (on 9 to 13 November, Piccadilly: Good Service for 78 hours with long gaps, out of 86).
- **Alternatives:** keep D38's order with a caveat on the card (no room on 1200x675 without crowding); drop the measured view from the card entirely.
- **Class:** `never-default` (publishing). **Recommendation:** keep it off until open item 2 is answered (compare the boards with TfL's own trains-operated figures for a week), then switch it on.
- **Settled 2026-11-15 (owner):** Accepted: the Honesty Gap stays off the card. The trains-run insight now carries the caveat "Boards can miss trains that ran." On the 1200x675 card it falls back to the Good Service % insight if the footer does not fit (it fits today).

### M6 league mechanics (D56 to D61)

These come from the rest of M6: divisions, the season table, the Recovery Time table, the strikes-excluded league and the sensitivity analysis. They entered on 2026-11-14, so the reminder date is 2026-11-17 21:00 UTC. All are `never-default`, and all are listed in every published file's `open_decisions`.

### D56. Accept ADR-015 (seed the divisions from two weeks)

- **Context:** PLAN M6 seeds the divisions from the first four weeks. Four complete weeks end on 6 December, so the divisions would start in January 2027. The owner asked for shorter time-based requirements on 2026-11-14.
- **Implemented ([ADR-015](adr/015-divisions-seed-from-two-weeks.md), `rpt_division_seeding`):**
  - seeded from the first `division_seeding_weeks: 2` complete weeks (W46 and W47);
  - labelled `provisional` until `division_full_seeding_weeks: 4` complete weeks exist;
  - before the seeding weeks exist, the output is an explicit `not_seeded` state with no table;
  - the divisions play from December 2026.
- **Alternatives:** four weeks, as the plan (divisions from January 2027); re-seed automatically when four weeks exist.
- **Class:** `never-default` (deviates from the plan).
- **Settled 2026-11-15 (owner):** ADR-015 accepted: divisions seed from two complete weeks, labelled provisional until four exist.

### D57. How divisions are formed and how lines move

- **Context:** PLAN M6 says "monthly promotion and relegation of three lines". It does not give the number of divisions, the monthly measure, or what happens to lines that cannot be ranked.
- **Implemented (`rpt_divisions_monthly`):**
  - two divisions: the ten best seeded lines in Division One, the other ten in Division Two (`division_one_size: 10`);
  - each month is ranked within its division by the Disruption Index over the month's London dates, with the weekly table's rules (D19, D20, D22);
  - at the month's end, the bottom three ranked lines of Division One swap with the top three ranked lines of Division Two (`division_moves: 3`; ties split by line id);
  - a line not ranked for the month (mostly closed for works, or nothing scored) neither goes up nor down. If a division has fewer ranked lines than places, fewer lines move, so both divisions keep ten lines;
  - while a month runs, `movement` shows where each line stands; it becomes a result once the month is complete;
  - lines level on index and Good Service % at a promotion or relegation place are split by line id (alphabetical);
  - a month in which any ranked line was observed under 90% (`is_provisional`) moves no one (settled 2026-11-15): ranks show, every line stays, and `movement_held_reason` is `provisional_month`. The whole month is held so the swap stays balanced;
  - a line added to the lines seed after seeding never joins a division until the divisions are re-seeded;
  - if a division month has not been built yet, its file says `pending`, never `seeded`;
  - `assert_divisions_keep_their_size` checks every month's Division One holds ten lines, this month and next.
- **Known limit:** the months are chained at compile time from `raw_start_date`, so the query grows with every month (quadratically in planning work, since each month's CTE builds on the last). It is small for the first seasons. Before it nears Athena's limits, store each finished month's membership in an incremental table and chain from that.
- **Alternatives:** three divisions (Tube, rail, low volume); rank months on the season measure; let unranked lines be relegated; split ties by the previous month's rank.
- **Class:** `never-default` (metric semantics, publishing).
- **Settled 2026-11-15 (owner):** Accepted: two divisions of ten, three up and three down, unranked lines stay put. A provisional month (a ranked line under 90% observed) moves no one; `rpt_divisions_monthly` holds the whole month and sets `movement_held_reason = provisional_month`.

### D58. The season table

- **Context:** PLAN 6.2 gives `rpt_season` the grain "line x season (April to March)", and M6 says it resets each April.
- **Implemented (`rpt_season`):**
  - seasons run from 1 April to 31 March in London dates, labelled like `2026-27`;
  - each line's standing is the declared view over every date of the season so far, with the weekly table's rules (D19, D20, D22);
  - dates before the collector's first observed minute (4 November 2026) are left out, so until April 2027 the table is the season to date;
  - `season/{season}.json` is published for every season with data.
- **Alternatives:** the calendar year; rank on points from weekly positions rather than on the pooled index.
- **Class:** `never-default` (metric semantics, publishing).
- **Settled 2026-11-15 (owner):** Accepted: the season runs April to March on the pooled index.

### D59. The Recovery Time table rests on D18, which is open

- **Context:** PLAN M6 asks for a Recovery Time table. D18 (what an incident is and what recovery measures) is not settled.
- **Implemented (`rpt_recovery_time`, and `recovery_time` in each league file):**
  - built on D18's current draft: recovery is the minutes from an incident's first to its last incident minute; open incidents are left out;
  - lines are ranked by median recovery, quickest first; equal medians go to fewer incidents and still-equal lines share a rank;
  - a line with no closed incident is not ranked (`no_recovered_incidents`);
  - every row and the published block say `definition_status: provisional_d18`.
- D18 itself is unchanged and still open. Settling it may change every number in this table.
- **Alternatives:** rank by mean or longest recovery; publish nothing until D18 is settled.
- **Class:** `never-default` (metric semantics, publishing).
- **Settled 2026-11-15 (owner):** Accepted: the Recovery Time table publishes with its provisional label.

### D60. Industrial action seed and the strikes-excluded league

- **Context:** PLAN 7.4 keeps strikes in the league, tags weeks from an industrial action seed, and exports a "strikes excluded" variant. Neither the seed's shape nor the exclusion rule is specified.
- **Implemented:**
  - `seed_industrial_action` lists 2026 action on the lines in scope, one row per action, each with its public source (publisher, title, date, URL):
    - the RMT Tube drivers' strikes: March and May (called off), April and 2 and 4 June (held), and 26 to 27 November, 17 to 18 December and 19 to 20 December (announced);
    - three Windrush line contractor strikes in February to April. The February one had no service impact; the outcome of the other two is unknown.
  - `rpt_league_strikes_excluded` drops, per line, the whole London dates of `held` or `announced` action that applies to it (a noon-to-noon strike drops both days), then sums and ranks the rest of the week with the weekly rules.
  - A week with no such date is the main league exactly. `assert_strikes_excluded_matches_league_without_strikes` checks this on every build, and a unit test checks it on the recorded week.
  - Each league file lists the action touching its window (`industrial_action`) and the variant (`strikes_excluded`, with `is_same_as_main`).
  - An `announced` row must be updated to `held` or `called_off` once its date passes. `assert_announced_industrial_action_is_current` warns three days after an announced action's last day if it has not been updated, and the daily ops report lists the row as a problem (owner-directed: a missed hand update must never stop the nightly build; runbook, "Industrial action seed").
  - `rmt-tube-2026-04-23` is marked `held` on the TfL announcement and later reports that drivers struck twice in April; no report from the day was found. It is before collection began, so it changes no published number.
- **Not included:** the Evening Standard's report that 16 and 18 June were replaced by 2 and 4 June (no primary source found). The 2027 dates were added on 2026-11-15 (see Settled).
- **Alternatives:** drop only the strike hours (noon to noon), not whole days; exclude only the lines that ran no service, from TfL's status that day.
- **Class:** `never-default` (metric semantics, publishing).
- **Settled 2026-11-15 (owner):** Accepted. The 26 and 27 November and December rows are confirmed as `announced`, and the five January and February 2027 rows are added (ITV, 6 November 2026, corroborated by Time Out and ianVisits).
- **Updated 2026-12-24:** the 17-18 and 19-20 December and 4-5 and 6-7 January rows are `called_off`. The RMT suspended them after Acas talks (Personnel Today, 16 December 2026); the February 2027 rows stay `announced`.

### D61. Sensitivity weight sets

- **Context:** PLAN 7.5 asks for weekly ranks to be re-run under "three alternative weight sets" with Spearman correlation and top and bottom three changes. The sets are not given.
- **Implemented (`sensitivity_weight_sets` seed, `rpt_weekly_status_mix`, `publish/sensitivity.py`):**
  - the three sets:
    - `flat_time`: every minute weighs 1;
    - `linear_severity`: severity weights 1 to 5 by order (Minor Delays, Special Service 1; Reduced Service 2; Severe Delays 3; Part Suspended and unplanned Bus Service 4; Suspended 5);
    - `peak_heavy`: peaks 3, weekends 0.5.
  - Each published week's ranked lines are re-ranked under each set from the same minutes.
  - `meta/methodology.json` gets, per week and set: Spearman's rho (ties averaged), the largest rank shift, and whether the top three or bottom three change.
  - A set re-weights the status ADR-004 chose under the base weights; it does not re-pick the worst status.
  - A week is skipped (no results) if any ranked line has no status mix rows, so a stale mart never re-scores a line as perfect.
  - Top and bottom three are compared as sets of lines, ordered with the line id as the last tie-break, so a tie at third place that only reorders can show as a change.
  - On W45 (4 to 8 November, about 70% observed, so not a complete week): rho 0.98 to 0.99, at most two places moved, top three unchanged under all three sets.
- **Alternatives:** other sets (for example severity squared, or no weekend discount); also re-pick the worst status under each set.
- **Class:** `never-default` (metric semantics, publishing).
- **Settled 2026-11-15 (owner):** Accepted: the three sensitivity weight sets.

### M7 decisions (D63, D64)

These come from the M7 hardening work (`feat/collate-c-m7`). D62 was not used. They entered on 2026-11-14, so the reminder date is 2026-11-17 18:00 UTC.

### D63. The open dataset's contents and licence

- **Context:** PLAN 8 lists `open-data/{yyyy-mm}/*.parquet` (M7) without contents or a licence. Republishing derived TfL data needs the attribution "Powered by TfL Open Data", and the project's own figures need a licence of their own.
- **Implemented** (`publish/open_data.py`, runbook "Monthly open data"):
  - one London calendar month per folder, exported on the 2nd;
  - `line_minute_status` (every line-minute, missing minutes flagged, TfL's reason text included), `line_daily` (`fct_line_daily`) and `line_weekly` (the declared-view columns of `fct_line_weekly` for the weeks that end in the month);
  - the measured view left out: it was built before D42 was settled, and adding `fct_line_measured_daily` to the monthly files is a follow-up that needs its own column list and caveat in the README;
  - a README and `manifest.json` in each folder, with the TfL attribution and terms link, and the derived figures offered under **CC BY 4.0**.
- **Not yet live:** every upload of open data, scheduled or manual, waits for the `OPEN_DATA_ENABLED` variable as well as H12, since a licence cannot be taken back once the files are mirrored. A manual dry run works now.
- **Alternatives:** the Open Government Licence v3.0 or ODbL for the derived figures; leave out TfL's reason text; weeks by their start date, which leaves the last week of a month incomplete on the 2nd.
- **Class:** `never-default` (publishing). **Recommendation:** accept, then set `OPEN_DATA_ENABLED`.
- **Settled 2026-11-15 (owner):** Accepted: CC BY 4.0 for our published figures and the open dataset, with "Powered by TfL Open Data" kept. `LICENSE` (MIT, code) and `LICENSE-DATA` (CC BY 4.0, figures) are added. `OPEN_DATA_ENABLED` remains an owner step after H12.

### D64. Iceberg maintenance covers the incremental tables, weekly

- **Context:** PLAN M7 asks for weekly `OPTIMIZE` and `VACUUM` on the curated tables. Only the staging models persist from run to run (incremental merges). Every other model is materialised as a table and rebuilt as a new table on each run, so it never collects small files or old snapshots.
- **Implemented** (`macros/iceberg_maintenance.sql`, runbook "Iceberg maintenance"): on London Sundays, after the build, `OPTIMIZE ... REWRITE DATA USING BIN_PACK` over the last 9 days of partitions, then `VACUUM`, on every incremental Iceberg model (today the 8 staging tables). VACUUM uses Athena's default snapshot age of 5 days, so time travel on staging reaches back about 5 days. It deletes only files no remaining snapshot uses; raw is never touched.
- **IAM:** the transform role's existing rights cover both statements: `glue:UpdateTable` on the prod database, and get, put and delete objects under the curated bucket's `prod/` prefix. No Terraform change.
- **Alternatives:** run it on every Iceberg table, which rescans tables rebuilt that morning for nothing; compact every partition each week; keep snapshots longer by setting `vacuum_max_snapshot_age_seconds` on the staging tables.
- **Class:** `auto-apply`. VACUUM is in the plan, and the scope only leaves out tables that have nothing to compact. **Default:** as implemented.
- **Settled 2026-11-15 (owner):** Accepted: weekly OPTIMIZE and VACUUM on the incremental tables as built.

## Settled

| Date | Decision | Outcome |
| --- | --- | --- |
| 2026-11-02 | Where the plan document lives | Local-only, not in git. |
| 2026-11-03 | Which status wins when a line has several (ADR-004, #5) | Highest weight wins. |
| 2026-11-03 | Deploy approval on a private repo on GitHub Free (ADR-005) | Merging is the approval, and merging deploys. |
| 2026-11-14 | D19 Disruption Index denominator (owner) | The recommended alternative: the time-weighted denominator. Disruption Index = 100 x sum of (severity weight x time weight) / sum of time weight over scored minutes, a time-weighted mean severity from 0 to 800. In `fct_line_daily`, `fct_line_weekly`, `rpt_monday_morning` and `publish/league.py`; the card subtitle describes the scale. |
| 2026-11-14 | D22 Planned statuses and lines mostly under works (owner) | The recommended option: a line is ranked only if it ran at least 50% of its scheduled hours (var `min_open_share_to_rank`, `MIN_OPEN_SHARE_TO_RANK`). Otherwise it keeps its index and shows "Not ranked: engineering works" in the marts (`unranked_reason`), the export, the share card and `post_snapshot.py`. Planned statuses other than closures keep their weights. D35 stays as it was and nests inside it (see D35). |
| 2026-11-14 | D36 Publish while decisions are open (owner) | The recommended option: publish with provisional labels. Cards and files keep the methodology note, provisional markers and `open_decisions`; `meta/methodology.json` lists the settled ones. Publishing still needs H12 and the `PUBLISH_ENABLED` variable (runbook, H12). The measured view stayed unpublished until D42 was settled the same day. |
| 2026-11-14 | D42 Publish the measured view (owner) | The recommended option: keep the D42 grain and denominators, and publish now that the gate passes under ADR-014. Measured fields (excess wait, long gaps, Honesty Gap, trains run, Experienced Reliability rank) are filled for each line-week whose own gate passes (D51); others carry `measured_withheld_reason`. The ADR-014 risk (boards that omit trains create gaps) is stated beside the Honesty Gap in the methodology. Contract `schema_version` 0.4.0. |
| 2026-11-14 | D44 Gate test severity (owner) | The recommended option: `gate_test_severity: error`. A failing gate turns `transform-daily` red and dbt skips everything downstream of `int_measured_hours`. Since D55 that is the measured tables only. |
| 2026-11-14 | D46 Accept ADR-014 (owner) | Accepted: the gate compares inferred trains with the trains on the boards; trains run against the timetable is its own measure. ADR-014 is marked accepted. |
| 2026-11-14 | D47 Line of the Week (owner) | As recommended: the largest fall in Disruption Index points among lines ranked and at least 90% observed in both weeks, with a null reason otherwise. |
| 2026-11-14 | D48 Wooden Spoon and worst incident (owner) | As recommended: the bottom-ranked line, split by line id; the incident with the most severity-weighted minutes. |
| 2026-11-14 | D49 Monday Morning Index (owner) | As recommended: the Disruption Index over each Monday 07:00 to 10:00 London time. |
| 2026-11-14 | D50 Engineering Works table (owner) | As recommended: weekly, per line, Part Closure counted in full. |
| 2026-11-14 | D55 A failing gate never holds back the declared view (owner) | Directed by the owner. The measured columns moved from `fct_line_weekly` to `fct_line_weekly_measured`, so the gate test at `error` skips only the measured models; the declared tables, league, divisions and season always build. Weeks the measured tables did not finish are withheld (`measured_not_rebuilt`). ADR-014, "Gate failures and the declared view"; checked by `tests/unit/test_dbt_gate_isolation.py`. |
| 2026-11-15 | D2, D3, D4 Accept ADR-007, ADR-008, ADR-009 (owner) | All three accepted. D1 / ADR-006 stays open until the Lambda concurrency quota is granted. |
| 2026-11-15 | D5 to D7, D9 Station budget, sqlfluff, plan checkbox, dbt unit tests in prod (owner) | The recommended option each: 50 stations, config kept, as written, tests kept. |
| 2026-11-15 | D8 Null-keyed prod rows (owner) | Settled by the D45 refresh. |
| 2026-11-15 | D10 Pin dbt-athena (owner) | Pinned to 1.11.x in `pyproject.toml`; `uv.lock` consistent. |
| 2026-11-15 | D11 ADR-010 (owner) | Accepted. The binding is in `infra/bootstrap`; it reaches AWS with `make bootstrap-apply` and the `all-roles` probe (owner steps). |
| 2026-11-15 | D12 to D15 Smoke-test poll, observer failures, automerge, ADR-011 (owner) | Accepted; ops jobs now fail when the observer role cannot be assumed; automerge removed; the merge gate stays. |
| 2026-11-15 | D16 to D18, D20, D21, D23, D24 M3 definitions and ADR-012, ADR-013 (owner) | All accepted as implemented. |
| 2026-11-15 | D25 to D35, D37 to D41, D43 Measured-view readings (owner) | All accepted. D27: Victoria and the eight lines link by vehicle id, District out. D25: same-destination condition is a later refinement. |
| 2026-11-15 | D45 `stg_arrivals` key and full refresh (owner) | Done: the prod refresh ran on 2026-11-14; transform-daily has passed since, including 493 of 493 on 2026-11-15. |
| 2026-11-15 | D51 to D54 Measured-view publishing (owner) | All accepted. The trains-run insight gets the caveat "Boards can miss trains that ran."; the 1200x675 card falls back to Good Service % if it does not fit. |
| 2026-11-15 | D56 to D61 League mechanics, ADR-015 (owner) | All accepted. D57 amended: a provisional month moves no one. D60: five 2027 strike rows added. |
| 2026-11-15 | D63, D64 Open data licence and Iceberg maintenance (owner) | CC BY 4.0 for the published figures; `LICENSE` and `LICENSE-DATA` added. Maintenance as built. |
| 2026-11-18 | D65, D66 Missing prediction directions and trains run without termini (owner) | Both accepted as implemented: a missing direction is filled from the same train (vehicle-id lines) or a one-way platform away from turnbacks, never for terminating trains or "Platform Unknown"; trains run is measured at core and branch stations only. Contract `schema_version` 0.8.0; W46 restated (Metropolitan trains run 67.5% to 76.7%, District 68.1% to 74.0%). |
| 2026-12-02 | D71 Countdown drift (owner) | As implemented: nearest countdown within 30 s of 2, 5 and 10 minutes, 200 matched predictions to show, published in the journey file. |
| 2026-12-02 | D72 Segment run times (owner) | As implemented: arrival to arrival with one dwell, 30 runs per band, Circle and Hammersmith & City and part weeks withheld, published in the journey file. |
| 2026-12-02 | D73 Step-free outage hours (owner) | As implemented: a lower bound from sightings, `not_observed` weeks null, published in the station files. |
| 2026-12-02 | D79 A timetable that drops weekdays keeps the earlier schedule for them (owner) | Carry forward: a weekday a timetable version leaves without a schedule takes the most recent earlier version's schedule for it, flagged `is_carried_forward`; with no earlier cover it stays a gap. Unblocks prod `transform-daily`, failing since 30 November. |
| 2026-12-03 | D68 Honesty Gap two-station rule (owner) | Accepted as written: an hour counts only when two core or branch stations in the same direction agree. `open_decisions` drops D68 once week 48 is republished. |
