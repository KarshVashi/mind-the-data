# ADR-023: The late-trip checker on every line it can answer for, with the cause TfL gave

Date: 2026-12-29
Status: proposed; showing Bakerloo, Jubilee, Northern and Victoria accepted 2027-01-01 (see Consequences). The cause reading and the refund outlook are not accepted.

## Context

ADR-022 launched the checker on the Central line only. Two things were asked for next:

1. **More lines.** The code never assumed one line: every table and query is keyed by line. What held it to the Central was the evidence (the incident check ran on the Central only) and storage. The store kept one row per train at a station, about 190 bytes each with its key: the Central line's 42 days measured 163 MB (858,000 passes), so 56 days is about 220 MB. The six Tube lines below have about five times the Central's station-line pairs (an estimate from station counts, not measured), well past Neon's free 0.5 GB.
2. **The cause.** The answer already quotes what TfL said during the trip. People asking "was it late?" usually also mean "can I get money back?". TfL refunds Tube and DLR delays of 15 minutes or more, and London Overground and Elizabeth line delays of 30 minutes or more, only for causes within its control, never for planned works or strikes, and publishes no list of which causes those are.

## Decision

### Every line whose trains can be followed

The lookup follows one train from the first station to the second by its vehicle id, so a line needs ids that stay with a train (D27) and stations that are not all ends of the line.

| Group | Lines | Why |
| --- | --- | --- |
| Loaded | Bakerloo, Central, Jubilee, Northern, Piccadilly, Victoria | Ids stable (seed_vehicle_id_lines) and no known board problem. In D75's dropout test, no long gap at the core and branch measurement stations held a dropped train on any of the six (Bakerloo 0 of 24, Central 0 of 87, Jubilee 0 of 34, Northern 0 of 77, Piccadilly 0 of 85, Victoria 0 of 59); across every station, Bakerloo had 1 of 59 and Piccadilly 1 of 260 |
| Each after its own incident check | Metropolitan; Circle; Hammersmith & City; Elizabeth line; the six London Overground lines | Metropolitan ids are only partly reliable; Circle and Hammersmith & City boards file some trains under each other on the shared section (D52), which can hide a train at a station and make a trip look slower; Elizabeth line and Overground trip ids are stable but untested here |
| Left out | District, DLR, Waterloo & City, trams | Unstable ids (D27); no ids; both stations are ends of the line; too few usable hours |

`late/mtd_late/lines.py` holds the three groups and their reasons; a test keeps them covering every line in `lines.csv`.

Loaded is not shown. The page and the API answer only for the lines in `SHOWN_LINES`: the Central, Bakerloo, Jubilee, Northern and Victoria (see Consequences). The Piccadilly is loaded and hidden. The `LATE_SHOWN_LINES` setting overrides it, for a local look at every loaded line, and a line is shown only once its first day is loaded.

### One row per station and London day

Migration `0002_every_line` replaces the per-train table with `station_day`: for each line, station, direction and London day, the seconds after the day's start and the vehicle at each, as two arrays in step. The lookup reads the few rows a question needs (two stations, the asked day and the next, and the comparison days) and follows trains in Python with the same rules as before (D81 unchanged; the lookup tests pass against it, with only their set-up of the store changed). A pass should cost about 8 bytes plus a share of its row, against about 190; the first full load measures it (see Consequences).

The migration empties `load_run`, so the next load fills every day again. The loader reads up to six days from Athena at once (each day is three queries of about five seconds, mostly waiting) and writes them one at a time, so the first fill of six lines, about 250 line-days (each line from 17 November, when station passes start), should fit one or two runs of the 20-minute load step.

### The cause, and a refund outlook that is never a decision

TfL often changes the reason within one status, and `int_status_intervals` keeps only a run's first, so the load cuts each run where the reason changes, from the minutes of `int_line_minute_status`. On the Central's 12 November, a Minor Delays run that began with "a faulty track" went on as "train cancellations" for six hours; uncut, a trip in those hours would have read as TfL's own fault. The load stores, with each piece, the cause its reason names by D74's rule (shared seed `disruption_cause_patterns`; tests check it against the dbt unit test case by case and against the dbt sample phrases), and works every stored cause out again on each run, so a seed edit reaches days already loaded. The web image needs no seed files.

**Off until this ADR is accepted.** `SHOW_REFUND_OUTLOOK` in `late/mtd_late/causes.py` is false: the page keeps D81's refund note, and the API leaves out the cause and the outlook. Accepting this ADR, the readings in `CONTROL` and the use of D74 here, switches it on in a one-line pull request. `LATE_REFUND_OUTLOOK=1` shows both on a local or preview service.

For a Yes only, the answer adds an outlook: **likely** when every cause named during the trip is plainly TfL's own equipment, trains or staff; **unlikely** when every named cause is plainly someone or something else, when the changes were planned, when a strike was called or named, or when the delay is under the line's refund threshold; **hard to say** otherwise, including a mix of the two, a status that showed no problem, and a trip with a stretch where no status was recorded. The reading of each cause is a short table in `late/mtd_late/causes.py`, kept narrow on purpose: train cancellations, late running, power faults and fires are "hard to say" because the words do not say whose fault it was. The page says it is this checker's reading, that TfL decides and compares with its own journey times, and how to claim; it never says a refund is owed.

## Consequences

- **Before any line beyond the Central is shown,** each runs the incident check of 2026-12-26 (disrupted times against ordinary times, and the reasons for Not known), and the results go in a data-quality page. A line whose ordinary times give a Yes stays out. The six loaded lines were checked on 2026-12-29 ([data-quality/2026-12-29-late-checker-six-lines.md](../data-quality/2026-12-29-late-checker-six-lines.md)): Bakerloo, Jubilee, Northern and Victoria pass; the Piccadilly waits for its Uxbridge branch to be explained.
- **Shown on 2027-01-01.** The owner asked for the four lines that passed to be shown, so `SHOWN_LINES` holds them with the Central and the Piccadilly stays out; merging that pull request (#107) is the owner's acceptance of this part. It does not accept the cause reading or the refund outlook: those stay proposed and off, and a Yes still carries D81's refund note. Between the merge and a line's first nightly load the line stays off the page, `/lines`, the stations and the trips, because a line answers only once one of its days is loaded.
- **Deploying** needs an order. The new web image reads `station_day`, and the old one reads `pass`, which the migration drops, so whichever goes first, the page cannot answer until the other follows. The runbook's "Moving to the every-line store" keeps that to a few minutes: pause Render's auto-deploy, merge, let the load apply the migration, then deploy the image by hand.
- **Storage**, measured on a local load from the prod tables on 2026-12-29: 47 MB for six lines over 42 days, about 63 MB at 56 days, against 163 MB for the Central alone before. The runbook records it too.
- **TfL's status describes the whole line.** A cause named for one section counts for a trip that never went near it; the page says the outlook is a reading.
- **Thresholds** (Tube and DLR 15 minutes, London Overground and Elizabeth line 30) were taken on 2026-12-29 from a published summary of TfL's refund rules, because TfL's own refund pages need a browser that runs scripts. The same day, the search summaries of TfL's refund pages on tfl.gov.uk gave the same figures; one page says "more than 15 minutes" where the others say "15 minutes or more", and the checker uses 15 or more. A last look at the pages in a browser is still due. Trams are unknown, and the outlook says so if trams are ever added.

## Alternatives considered

- **Smaller rows, one per train** (small integer ids for lines, stations and vehicles): about 2.3 times smaller, still not enough for six lines in 0.5 GB.
- **A shorter window** (42 days instead of 56): changes D81 and makes weekend answers rarer; storage would still not fit.
- **A paid database:** possible later; not needed once a pass costs a few bytes.
- **Asking TfL which causes it refunds:** worth doing, but the outlook can launch saying it is a reading.
