# Late-trip checker: do its answers match TfL's own reports?

Run on 26 December 2026 against the live store (Central line, loaded 17 November to 24 December), as the read-only user, with the same lookup code the page uses (ADR-022, D81). This is a consistency check, not the owner's 10-trip accuracy check: it shows whether the verdicts line up with real incidents, not whether "took" is right to the minute.

## Method

Ten trips between busy stations that are not ends of the line, in both directions: Oxford Circus and Stratford, Notting Hill Gate and Bank, Shepherd's Bush and Liverpool Street, Leytonstone and Tottenham Court Road, Marble Arch and Mile End.

- **Disrupted times:** every 10 minutes inside each unplanned run of TfL status other than Good Service in the last 28 days (114 runs), for all ten trips.
- **Ordinary times:** random moments at least 30 minutes away from any such run, one random trip each.
- **Why answers are Not known:** 1,500 random moments across the 28 days, one random trip each, tallied by reason, hour and kind of day.

## Results

| Asked | Answered (Yes or No) | Yes |
| --- | --- | --- |
| Disrupted times | 15,310 of 24,550 | 114 |
| Ordinary times | 235 of 600 | 0 |

Every Yes came while TfL was reporting disruption, and none at ordinary times. The clearest case: on Tuesday 22 December TfL reported no service between Liverpool Street and Epping after a trespasser at Leytonstone, until 19:51. Asked about Oxford Circus to Stratford at 18:43, the checker says the first train arrived at 19:54, 71 minutes later against a usual 21.

**Why Not known** (1,500 random moments; 651 Not known):

| Reason | Count | Where |
| --- | --- | --- |
| Too few days to compare | 417 | Every Saturday and almost every Sunday: the store holds 5 of each, and a day needs 5 others of its kind |
| Outside service hours | 174 | Weekday nights, roughly 01:00 to 05:00, when the line is closed |
| Not loaded yet | 53 | 25 December, and late on 24 December (an answer needs the next day loaded) |
| Collection gap | 7 | Under 0.5% of questions |

On weekdays in service hours almost every question gets an answer. Weekend answers should start once the store holds a sixth Sunday (Boxing Day counts as one) and a sixth Saturday (2 January).

## What it means

- The verdicts are safe to show: a Yes points at a real incident.
- The 10-trip check, or a replacement for it, is still needed before claiming the times are right to the minute.
- Until early January, weekend questions get Not known. That is the 56-day comparison window filling up, not missing data.
