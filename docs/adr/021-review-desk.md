# ADR-021: A local review desk for disruption causes

Date: 2026-12-24
Status: proposed

## Context

D74 sorts TfL's status texts into 19 causes with keyword rules (`disruption_cause_patterns`). The models have been built but unpublished since 20 November, because nobody has measured how often the rules name the right cause. D74 cannot be settled on a guess.

The step-free rule (D73) shows the cost of measuring by hand without keeping the work. On 20 November, 330 texts were judged and 11 found wrong (methodology, "Step-free access"). The result is kept as prose. No list of the texts and the answers given was kept, so the check cannot be run again when the rule changes.

The cause rules will change: gaps in them are already visible, and each fix should show its effect on accuracy in the same pull request. So the answers have to outlive the first measurement, in a form a later rule version, and later a classifier, can be scored against.

How accuracy is measured is its own decision, D80, and does not depend on the tool chosen here.

## Decision

Build a small review desk, to be added in later pull requests, that runs only on the owner's laptop, under `review/mtd_review/`:

- **Postgres** will keep the answers. It will refuse a second first answer to the same text, an unknown cause, a stale replacement and any edit or deletion of history, and it will compare two versions of the rules against the same answers. The database will live in `~/.local/share/mtd-review/`, never in the repo.
- **FastAPI** will be the only way in. It will serve one text at a time without the rule's answer, store the answer, and turn a refused write into a clear error. It will bind to `127.0.0.1` only.
- The answers will be saved to `review/labels/disruption_causes.csv`, which reaches git by pull request. CI will build the accuracy report from that CSV and the seed, with no database.

### Fixed rules

1. **The pipeline never reads Postgres.** Delete the database and every build, publish and page still works.
2. **Git holds the record.** The CSV can rebuild the database, and saving again gives the same bytes.
3. **Labels never change a published figure.** They measure the rules. Changing a rule is a normal seed edit.
4. **Nothing is hosted.** No AWS change, no Terraform, no secret, no cost.
5. **Label the text, not the incident.** `int_incidents` rebuilds in full and its key depends on the start time, so a changed incident definition would orphan labels tied to it.
6. **Never show the rule's answer before the owner has decided.** It would sway the answer and flatter the rule.

### Why it breaks no standing line

- **The plan's non-goal of a live API or real-time dashboard (the plan is kept privately).** That non-goal is about what the project serves to the public. The desk serves nothing to anyone: it listens on the loopback address of one laptop, and nothing published reads it or links to it. The website still reads static JSON regenerated weekly.
- **"Nothing here may add server state, accounts or a second platform."** That line is in ADR-018 (Should I Run) as drafted; it is still in an open draft and not on `main`, so this reading is to be checked again when it lands. Its concern is state held on a server for the people who use a published product. The desk holds no one's data but the owner's own answers, has no accounts, and runs on no platform the project operates. Its state is a working copy; the record is the CSV in git (rule 2), and losing the database loses nothing that cannot be rebuilt from it.

### When to remove it

If nothing has been labelled for three months after D74 is settled, delete `review/mtd_review/` and keep the CSV and the report. The CSV stays the measurement record either way.

## Alternatives considered

- **A CSV and a short script.** At today's size this would also do the job: a few hundred texts fit in a spreadsheet, and a script can score the rules against it. The desk is chosen anyway because of how the answers will be used, not how many there are. The owner will read texts more than once (D80's second pass is the first case), the history of changed answers has to be kept rather than overwritten, and every version of the rules, and later a classifier, has to be compared against the same answers. A spreadsheet allows a silent overwrite, a duplicate row or a misspelt cause, and shows the rule's answer in the next column unless it is hidden by hand. If those uses turn out not to happen, remove the desk and keep the CSV.
- **SQLite.** It needs no server, which is its main appeal. It was not chosen because the rules the answers depend on are easier to make certain in Postgres: stored generated keys, partial unique indexes, composite foreign keys and a row trigger that refuses updates and deletes, with concurrent answers tested against a real server. The test cost is small: a throwaway server started with `initdb` and `pg_ctl` on a Unix socket, with no Docker and no workflow change.
- **A hosted service** (a small cloud database or a hosted app). It would let answers be given from anywhere, but it needs AWS resources, Terraform, a secret and a monthly cost, adds a login to protect, and would be the project's first server holding state. None of that buys anything for one reader at one desk.

## Go or no-go

To be filled after the first fetch: text count, time to label 20 texts, what was awkward.

The first fetch reads the distinct disrupted status texts from prod, read-only, and the owner labels the 20 with the most minutes in a spreadsheet, timed. This is a timing exercise only: its answers are not part of D80's sample and never count towards precision. It is a no-go if the spreadsheet handled those 20 well enough to do D80's sample the same way, or if no labelling is expected once D74 is settled. On a no-go, D80 still applies: the sample is drawn into the CSV by a script, labelled by hand, and the report is built from it with no database.

This record stays proposed until the section above is filled and the owner has said go.

## Consequences

- D74 gets a measured precision per cause (D80), and a change to the patterns shows its effect on accuracy in the pull request that makes it.
- A later automatic classifier can be scored as another judge against the same answers.
- It will add a Postgres dependency for the review tests only, in a `review` dependency group kept out of the Lambda package. With no Postgres binaries, the review tests will skip on a laptop and fail in CI, so CI cannot pass while testing nothing.
- Using the desk for another rule (D69 planned works, D73 step-free) would need a migration that adds the question to the stored answers. Not planned.
- Revisit under the removal rule above, or if the answers ever need a second reader.
