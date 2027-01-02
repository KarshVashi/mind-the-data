# mind-the-data

London rail reliability data products. The first is the **Tube League Table**: a weekly ranking of London's Tube, Elizabeth line, DLR, Overground and tram lines, built from TfL's live API.

Each line is ranked two ways:

- **Declared view, the Disruption Index:** what TfL's status feed said, minute by minute, weighted by severity and time of day.
- **Measured view, Experienced Reliability:** how long passengers waited beyond the timetable, inferred from arrival boards at about 50 stations.

The headline is the **Honesty Gap**: hours in which a line showed Good Service while the boards recorded a long gap between trains.

**Live table:** [karshvashi.com/tube/](https://karshvashi.com/tube/)

## Engineering highlights

- CI runs the pre-commit hygiene hooks and `make check` (ruff, mypy, tests, sqlfluff, dbt parse, terraform validate, tflint): [.github/workflows/ci.yml](.github/workflows/ci.yml), [Makefile](Makefile).
- Over 750 test functions (765 counted, 1,570 cases with parametrisation) in [tests/](tests/), running on recorded fixtures with no calls to TfL or AWS; mypy runs in strict mode over `src` and `tests` ([pyproject.toml](pyproject.toml)).
- Terraform modules for the CI roles assumed through GitHub OIDC and for the CloudWatch alarms: [infra/modules/ci_role/](infra/modules/ci_role/), [infra/modules/alarms/](infra/modules/alarms/).
- dbt models with unit tests on hand-built inputs and singular data tests: [transform/models/marts/_unit_tests.yml](transform/models/marts/_unit_tests.yml), [transform/tests/](transform/tests/).
- A quality-gate test at `error` severity stops the daily dbt build rather than publishing measured numbers from a bad inference: [transform/tests/assert_measured_hours_pass_the_gate.sql](transform/tests/assert_measured_hours_pass_the_gate.sql).
- Scheduled workflows for the daily transform, the weekly publish and the daily and weekday-daytime ops checks: [transform-daily.yml](.github/workflows/transform-daily.yml), [publish-weekly.yml](.github/workflows/publish-weekly.yml), [ops-daily.yml](.github/workflows/ops-daily.yml), [ops-daytime.yml](.github/workflows/ops-daytime.yml). [late-keepalive.yml](.github/workflows/late-keepalive.yml) keeps the late-trip checker awake by day.

## How it works

```text
TfL API ──every minute──► Lambda poller ──► S3 raw (gzipped NDJSON, kept forever)
                                                │  Glue catalog, partition projection
                                                ▼
                       dbt on Athena (daily) ──► Iceberg tables: line-minutes, incidents,
                                                │  inferred arrivals, headways, weekly scores
                                                ▼
                 weekly export (Mondays) ──► JSON + share cards ──► Cloudflare R2 ──► website
```

1. A Lambda polls TfL every minute for line status, disruptions and the arrival boards at about 50 measurement stations, and stores every response unchanged, failures included, so missing data is never mistaken for good service.
2. A daily GitHub Actions job runs dbt on Athena, turning raw snapshots into Iceberg tables: the status of every line in every minute, incidents, inferred train arrivals, headways against the timetable, and daily and weekly scores per line.
3. Every Monday a second job exports the latest complete week as schema-validated JSON, renders share cards in headless Chromium, uploads both to Cloudflare R2 and triggers a rebuild of the website.
4. On the 2nd of each month the same job publishes the month as an open dataset: minute-level declared status and the daily and weekly facts, as Parquet, with a README and a checksummed manifest.
5. The daily job also copies the station passes of six Tube lines, and TfL's status with the cause it names, into a small Postgres store. A read-only web service uses it to answer "was my train really late?" for one trip at a time, with a reading of whether TfL is likely to refund it ([methodology](docs/methodology.md#late-trip-checker), ADR-022, ADR-023).

It is designed to run for under £5 a month, unattended, with CloudWatch alarms and daily health checks. November, the first full month, cost 5.88 USD with VAT (4.90 before), above the plan's estimate ([docs/cost.md](docs/cost.md)). Every Sunday the staging tables are compacted and vacuumed.

- [docs/architecture.md](docs/architecture.md): the components, data flow and security model.
- [docs/methodology.md](docs/methodology.md): how every number is computed, and its known limits.
- [docs/site-integration.md](docs/site-integration.md): the published files and how the website reads them.
- [docs/runbook.md](docs/runbook.md): operating it (alarms, re-runs, backfills, key rotation), and the steps only the owner can do.
- [docs/cost.md](docs/cost.md): what it costs, from Cost Explorer.

## Asking the checker from a program

The late-trip checker answers programs as well as people, with the same answers as its page (ADR-024). Nobody signs in. Requests are rate limited like the page's (D82), and the free service sleeps when idle, so the first request after a quiet spell can take about a minute or say the database is waking up: ask again.

**The JSON API.** Three read-only routes. The lines it answers for, then one trip. Replace `YYYY-MM-DDTHH:MM` with a time in the last 28 days, in London time, such as `2026-12-29T08:20`; an older one is refused as `too_old`:

```sh
curl https://late.karshvashi.com/lines
curl 'https://late.karshvashi.com/trips?line=central&from=940GZZLUSTD&to=940GZZLUOXC&at=YYYY-MM-DDTHH:MM'
```

`GET /lines/{line}/stations` gives each station's id, name and whether it is an end of the line. An answer has a `verdict`: `late_15` (15 or more minutes longer than usual), `not_late_15` (not 15 or more minutes over usual, which is not the same as on time), `no_train` (unclear: no train seen making the trip within 90 minutes, so neither late nor not late) or `not_known`, with a `reason` and a plain `message`. A question it will not answer gets a 4xx with `{"detail": {"code": ..., "message": ...}}`. The checker never decides refunds; only TfL does. [docs/methodology.md](docs/methodology.md#late-trip-checker) says how each answer is worked out.

**The MCP server.** MCP clients connect to `https://late.karshvashi.com/mcp` (streamable HTTP; each request gets one JSON response, and nothing is streamed). Its tools are `list_lines`, `find_stations` and `check_trip`; `check_trip` takes station names as well as ids and, when a name could be more than one station, says so and lists the candidates rather than picking one.

An example, run against the test store in `tests/late/` (a made-up Central line whose ids are short, where the live ones look like `940GZZLUSTD`), with the refund outlook off as it is live. The second text block repeats `structuredContent` as JSON and is shortened here. A late trip:

```json
{"jsonrpc": "2.0", "method": "tools/call", "id": 1, "params": {"name": "check_trip", "arguments": {"line": "central", "from_station": "Stratford", "to_station": "Oxford Circus", "at": "2026-12-10T08:25"}}}
```

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "content": [
      {
        "text": "Longer than usual by about 20 minutes.\nCentral line, Stratford to Oxford Circus, at 08:25 GMT on 10 December 2026.\nVerdict late_15: 15 or more minutes longer than usual.\nOnly TfL decides refunds.",
        "type": "text"
      },
      {
        "type": "text",
        "text": "(the same JSON as structuredContent)"
      }
    ],
    "structuredContent": {
      "line": "central",
      "line_name": "Central line",
      "from": {
        "id": "STD",
        "name": "Stratford"
      },
      "to": {
        "id": "OXC",
        "name": "Oxford Circus"
      },
      "asked_at": "2026-12-10T08:25:00Z",
      "asked_at_london": "2026-12-10T08:25+00:00",
      "verdict": "late_15",
      "reason": null,
      "message": "Longer than usual by about 20 minutes.",
      "took_minutes": 45.0,
      "usual_minutes": 25.0,
      "compared_days": 13,
      "late_minutes": 20,
      "arrived_at": "2026-12-10T09:10:00Z",
      "tfl_said": [],
      "status_not_recorded": true,
      "strike_day": false,
      "data_to": "2026-12-24",
      "answered": true
    },
    "isError": false
  }
}
```

And one it cannot judge, on Christmas Eve, when TfL runs a special timetable. It is an answer, not an error, with `answered` false. The request is the same with `"at": "2026-12-24T18:00"`; the result, shortened to its first text block and the fields that say why:

```json
{
  "content": [
    {
      "text": "TfL runs a special timetable over Christmas and New Year, so there is no usual time to compare with and we cannot say.\nCentral line, Stratford to Oxford Circus, at 18:00 GMT on 24 December 2026.\nVerdict not_known: the checker cannot say. Report it as not known.\nReason: special_timetable.",
      "type": "text"
    }
  ],
  "structuredContent": {
    "verdict": "not_known",
    "reason": "special_timetable",
    "message": "TfL runs a special timetable over Christmas and New Year, so there is no usual time to compare with and we cannot say.",
    "took_minutes": null,
    "usual_minutes": null,
    "answered": false
  },
  "isError": false
}
```

**Changes.** Fields may be added to any answer; ignore those you do not know. None is removed, renamed or given a new meaning without a note here first (ADR-024), and the MCP server's `serverInfo.version` goes up with it. No such change yet.

## Running it

Requirements: [uv](https://docs.astral.sh/uv/), Terraform 1.10 or later, [tflint](https://github.com/terraform-linters/tflint). `make check` needs network access: it builds the Lambda package and initialises the Terraform and tflint plugins.

```sh
git clone https://github.com/KarshVashi/mind-the-data.git && cd mind-the-data
make install      # Python 3.12 environment from uv.lock, and the pre-commit hook
make check-fast   # ruff, mypy, unit tests
make check        # the full gate CI runs: also sqlfluff, dbt parse, terraform validate, tflint
make help         # every target
```

Tests never call TfL or AWS: they run on recorded fixtures in `tests/fixtures/`.

**Try the publish step offline,** from recorded mart results:

```sh
uv run playwright install chromium   # once, for the share cards
uv run python -m mind_the_data.publish.export \
  --recorded tests/fixtures/marts --week 2026-W45 --allow-incomplete --out-dir build/publish
```

That writes the league, line, methodology and index JSON files, validated against `src/mind_the_data/publish/contract/`, and the two PNG cards under `build/publish/`.

**Against AWS.** Reading real data needs the dev identity and the settings in `env.example` (runbook, H11 and "dbt connection settings"); then `make dbt-build-dev` builds the models into the dev database. Deploying is done only by CI: merging to `main` applies the reviewed Terraform plan.

## Layout

| Path | Contents |
| --- | --- |
| `src/mind_the_data/` | ingest Lambdas, arrival-inference reference, publish code, ops checks |
| `transform/` | dbt project (Athena, Iceberg): seeds, staging, intermediate, marts, tests |
| `infra/` | Terraform: `bootstrap/` (human-applied CI roles), `modules/`, `envs/prod/` |
| `config/` | lines and measurement stations |
| `late/`, `pg/` | late-trip checker: the store's load, the web service and its image, and shared Postgres helpers |
| `tests/` | unit and integration tests, recorded fixtures |
| `docs/` | architecture, methodology, runbook, ADRs, decisions, data-quality reviews |

## Design decisions

Each has a short record in [docs/adr/](docs/adr/). The main ones:

| Decision | Record |
| --- | --- |
| Lambda + S3 + Athena/Iceberg + dbt + GitHub Actions, for under £5 a month | [ADR-001](docs/adr/001-stack.md) |
| Poll every 60 s; revisit after the week-one review | [ADR-002](docs/adr/002-polling-interval.md) |
| Raw is gzipped NDJSON envelopes with failures recorded | [ADR-003](docs/adr/003-raw-format.md) |
| Overlapping statuses: the highest weight wins | [ADR-004](docs/adr/004-multiple-statuses.md) |
| CI roles owned by a human-applied bootstrap; merging to `main` is the deploy approval | [ADR-005](docs/adr/005-ci-role-ownership.md) |
| OIDC trust on the repository's immutable id, bound to each workflow file | [ADR-009](docs/adr/009-oidc-immutable-subjects.md), [ADR-010](docs/adr/010-workflow-bound-ci-roles.md) |
| Low-risk pull requests merge through a gate that always runs `main`'s rules | [ADR-011](docs/adr/011-merge-gate.md) (accepted) |
| Metric models rebuild in full from the seeds, so a definition change applies to all history | [ADR-012](docs/adr/012-run-models-rebuild-in-full.md) (accepted) |

Metric definitions that the plan left open are listed in [docs/DECISIONS.md](docs/DECISIONS.md) with what was implemented and the alternatives. The methodology records how each was settled.

## Status

See [docs/STATUS.md](docs/STATUS.md) for detail.

- **Collecting** every minute since 4 November 2026.
- **Declared view** (Disruption Index): built and running daily in prod.
- **Measured view** (Experienced Reliability, Honesty Gap): built, and its quality gate now passes under ADR-014 (87.1% of judged core-station Tube hours in band on 9 to 13 November against 80%). Week 48 was published with measured figures; Circle and Hammersmith & City are withheld (D52).
- **Publishing:** export, share cards, R2 upload and the weekly workflow are built, and the owner has agreed to publish with provisional labels (D36). Weekly publishing is live: each Monday's files go to `data.karshvashi.com`, and the site at [karshvashi.com/tube/](https://karshvashi.com/tube/) shows the latest week (week 52 on 28 December).
- **League mechanics:** divisions, the season table, the strikes-excluded league and the sensitivity analysis are built (M6).
- **Late-trip checker** (ADR-022, ADR-023): live at [late.karshvashi.com](https://late.karshvashi.com) for the Central, Bakerloo, Jubilee, Northern and Victoria lines. All six lines loaded have had their incident check ([six lines](docs/data-quality/2026-12-29-late-checker-six-lines.md)); the Central and the four others passed and are shown, and the Piccadilly is loaded but waits for its Uxbridge branch to be explained. It is loaded nightly and answers for trips in the last 28 days (weekend trips from 28 December, once six of each kind of day are loaded). Its verdicts match TfL's incident reports ([data quality](docs/data-quality/2026-12-26-late-trip-checker.md)). A shared answer previews its own verdict. It is rate limited per client and for everyone, with a cap on database connections; it logs no addresses or questions, and keeps only a salted hash of each recent client's address, in memory, for a few minutes (D82).
- **Operations:** weekly Iceberg maintenance, a full refresh through CI, and the monthly open dataset are built. The open data is licensed CC BY 4.0 (D63); it goes out once `OPEN_DATA_ENABLED` is set (H12 is done).

## What's next

- Re-run the measured view's quality gate review now that eight more Tube lines link by vehicle id (D27).
- Late-trip checker: explain the Piccadilly's Uxbridge branch before showing it; decide on the cause reading and refund outlook (ADR-023).
- The December cost report, the first month with every-station collection running throughout (November's is in [docs/cost.md](docs/cost.md)).
- Later: passenger weighting from station entry and exit counts, scaling part suspensions by the affected section, a cause breakdown of disruption reasons, and validation against TfL's own operated-trips figures.

## Licence

- **Code:** MIT, see [LICENSE](LICENSE).
- **Published figures and open data:** CC BY 4.0, see [LICENSE-DATA](LICENSE-DATA) (D63). Credit "mind-the-data".
- **TfL source data** stays under [TfL's own open data terms](https://tfl.gov.uk/corporate/terms-and-conditions/transport-data-service) and needs the attribution "Powered by TfL Open Data".

Data: Powered by TfL Open Data.
