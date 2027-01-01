# Late-trip checker on six lines: do the answers match TfL's own reports?

Run on 29 December 2026 against a local copy of the every-line store (ADR-023), loaded from the prod tables for 17 November to 28 December, with the same lookup code the page uses. It repeats the check of [2026-12-26](2026-12-26-late-trip-checker.md) for Bakerloo, Central, Jubilee, Northern, Piccadilly and Victoria, and adds the refund outlook. Nothing here is shown on the live page: only the Central is shown until a line passes this check (ADR-023, Consequences).

## Method

For each line, five trips between stations that are not ends of the line, picked along its longest route in both directions.

- **Disrupted times:** every 20 minutes inside each unplanned run of TfL status other than Good Service in the last 28 days, for all five trips, at most 3,000 questions per line, sampled evenly.
- **Ordinary times:** 400 random moments at least 30 minutes from any such run, one random trip each.
- **Why answers are Not known:** 600 random moments, one random trip each.
- **Refund outlook:** tallied over the disrupted Yes answers.

The local copy was loaded through the dev Athena workgroup reading the prod database, with the owner's approval. The owner's login cannot run queries in the prod workgroup; the nightly load uses the prod workgroup as the transform role. The Central line's 42 days came to 857,934 passes, the same count as the live store, so the new layout keeps every pass.

## Results

| Line | Disrupted runs | Disrupted answered | Disrupted Yes | Ordinary answered | Ordinary Yes | Not known of 600 (few days / hours / gap / not loaded) |
| --- | --- | --- | --- | --- | --- | --- |
| Central | 82 | 2,525 of 3,000 | 102 | 178 of 400 | 5 | 153 (57 / 87 / 8 / 1) |
| Bakerloo | 68 | 1,950 of 2,585 | 132 | 240 of 400 | 3 | 186 (58 / 126 / 2 / 0) |
| Jubilee | 53 | 1,408 of 1,610 | 141 | 307 of 400 | 1 | 109 (28 / 77 / 2 / 2) |
| Northern | 52 | 1,671 of 1,760 | 49 | 287 of 400 | 1 | 97 (9 / 82 / 2 / 4) |
| Piccadilly | 67 | 1,368 of 2,725 | 145 | 186 of 400 | 9 | 140 (70 / 60 / 8 / 2) |
| Victoria | 23 | 929 of 960 | 2 | 292 of 400 | 0 | 103 (23 / 77 / 1 / 2) |

### The 19 Yes answers at ordinary times

| Explanation | Count | Lines |
| --- | --- | --- |
| Planned changes (Part Closure), which the check leaves out of disrupted times | 4 | Central 13 and 26 December, Bakerloo 6 December, Piccadilly 24 December |
| Christmas timetables: 26 and 27 December mornings compared with ordinary Saturdays and Sundays | 4 | Central 27 December (twice), Jubilee and Northern 26 December |
| A disruption began during the trip | 2 | Bakerloo 17 December, Piccadilly 22 December |
| Piccadilly trips onto the Uxbridge branch, 15 to 30 minutes over usual while TfL showed Good Service | 7 | Holborn to South Harrow, Gloucester Road to Ruislip |
| Not explained, Good Service throughout | 2 | Central 15 December 05:16 (first trains), Bakerloo 3 December 18:37 |

### Refund outlook on the 571 disrupted Yes answers

| Line | Likely | Unlikely | Hard to say | Most common reason for Hard to say |
| --- | --- | --- | --- | --- |
| Central | 11 | 25 | 66 | Train cancellations (49) |
| Bakerloo | 60 | 4 | 68 | Train cancellations (48) |
| Jubilee | 76 | 0 | 65 | No cause given (29), fire alerts (28) |
| Northern | 39 | 2 | 8 | Fire alerts (8) |
| Piccadilly | 12 | 0 | 133 | No cause given (115) |
| Victoria | 0 | 0 | 2 | Train cancellations (2) |
| All | 198 (35%) | 31 (5%) | 342 (60%) | |

## What it shows

- **Jubilee, Northern and Victoria** pass apart from the Christmas timetables: no other Yes at ordinary times. Victoria gives few Yes answers at all (2 of 929 disrupted), because few of its disruptions were long enough.
- **Update, 2027-01-01:** the four lines that pass were shown that day at the owner's request; the Piccadilly stays hidden.
- **Bakerloo** passes at about the Central's level: one unexplained Yes of 240 ordinary answers.
- **Piccadilly should wait.** Seven ordinary-time Yes answers are trips onto the Uxbridge branch, a branch served by fewer trains, where TfL's status showed no Piccadilly service between Rayners Lane and Uxbridge on 12 days between 28 November and 15 December, giving leaf fall as the reason. Whether trains were cut on these days while Good Service showed needs a closer look. Its most common "no cause" text by hours is that leaf-fall closure, which D74's patterns do not read.
- **The Christmas timetables affected the live Central page too.** A question about Boxing Day or the night after it was compared with ordinary Saturdays and Sundays, so an early-morning trip then read as late. D81 now answers Not known on Christmas and New Year service days and leaves them out of usual (Special timetable, amended 2026-12-29), which removes these four.
- **TfL's words decide the outlook.** Six in ten Yes answers are Hard to say, mostly because TfL gave "train cancellations" or no cause. On the Central, "train cancellations" alone is 383 of 653 disrupted hours in the live store.

## Size and speed

- Six lines over 42 days take 47 MB, of which `station_day` is 39.5 MB; about 63 MB at 56 days, well inside Neon's free 0.5 GB. The old layout took 163 MB for the Central alone.
- The 252 line-days loaded in about six minutes with six readers. The Central's 42 days scanned 0.06 GB in Athena.

## Open decisions

1. Add "leaf fall" to D74's patterns under Flooding and weather. This also changes the league's cause breakdown.
2. Which lines to show first: Jubilee, Northern, Victoria and Bakerloo pass; Piccadilly waits for the Uxbridge branch to be explained.

Days with a special timetable were decided on 2026-12-29: Not known, and left out as comparison days (D81).
