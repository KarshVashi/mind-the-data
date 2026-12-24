# Disruption causes: how often the rules name the right cause

Built by `make review-report` from `review/labels/disruption_causes.csv` and `transform/seeds/disruption_cause_patterns.csv`. Do not edit by hand; a unit test fails when this file is out of date. The method is D80 in `docs/DECISIONS.md`: the question is which cause a text names first.

Rules in this checkout: `rule@ea8d71308aee`. The rules the sample was drawn with are recorded in D80.

No texts have been labelled yet.

## Measured accuracy

One row per group of the frozen sample: the texts the rules named with that cause when the sample was drawn. Agreed means the reader's current pass-1 answer is the same cause. This describes the rules as they were when the sample was drawn, so it does not change when a pattern does. Only sampled texts count; answers to texts outside the sample never do. There is no overall figure, because groups are sampled at different rates. A group read only in part with fewer than 10 answers shows too few.

No sample has been drawn yet.

## Current rules on the same texts

One row per cause the reader chose, over every answered text, sampled or not: how many the rules in this checkout now name the same way. It shows whether a pattern change made anything worse. It is not a fresh accuracy figure: the texts were not drawn for these rules, and the gaps list favours texts the rules could not name.

No answers yet.
