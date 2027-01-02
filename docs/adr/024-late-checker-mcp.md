# ADR-024: An MCP server at /mcp, and the JSON API as a documented interface

Date: 2027-01-01
Status: proposed

## Context

The late-trip checker (ADR-022, ADR-023) answers one question, "was this trip 15 or more minutes longer than usual?", on a page and through a small JSON API: `GET /lines`, `GET /lines/{line}/stations` and `GET /trips`. The API was built for the page's own tests and was never described as something others could rely on.

Programs that want to ask the same question now mostly speak MCP (Model Context Protocol): an MCP client connects to an MCP server, lists its tools and calls them with arguments. A client can call a JSON API too, but only if someone writes the glue, and the glue is where the checker's rules get lost: a client that maps `not_known` to "not late", fills in a missing time, or reads `not_late_15` as "on time" gives a wrong answer in the checker's name.

The service runs on free plans (ADR-022): one Render process with 512 MB that sleeps after 15 idle minutes, and a Neon database that scales to zero, read through a user that can only select, with a 2-second statement limit. Every path that reaches the database is rate limited and database work is capped at a few connections (D82). Nobody signs in.

## Decision

### A read-only MCP server inside the service

`https://late.karshvashi.com/mcp` is an MCP server in the same process as the page (`late/mtd_late/mcp_server.py`), built on the official Python SDK (`mcp` 2.3.0, the newest release the lock's two-week `exclude-newer` window allows). It has three tools, all marked read-only, idempotent and closed-world:

| Tool | Arguments | Answers with |
| --- | --- | --- |
| `list_lines` | none | `GET /lines`'s JSON |
| `find_stations` | `line`, `query` (part of a name; empty lists every station) | `GET /lines/{line}/stations`'s JSON, only the stations that match |
| `check_trip` | `line`, `from_station`, `to_station` (ids or names), `at` (London local time) | `GET /trips`'s JSON, plus `answered` |

Every argument is held to the API's 40 characters. `at` goes through the API's own parser, so a time with no offset is London time.

**One code path.** The routes and the tools call the same `Checker` (`late/mtd_late/web.py`), so the tools answer only for the lines in `SHOWN_LINES`, leave out the cause and the refund outlook while `SHOW_REFUND_OUTLOOK` is off, and refuse exactly what the API refuses. The only thing the tools add is turning a station name into an id. A test asks both interfaces the same questions and requires the same fields.

**Station names.** A passenger says "Oxford Circus", not `940GZZLUOXC`. A station argument is taken as an id (any case), else as a name, ignoring case, punctuation, "&" against "and", a trailing "station" and a bracketed part such as "(Central)". Only an exact match is used. A name that matches no station, or more than one, or only part of a name, is refused with code `ambiguous_station` and the candidates (id, name, whether each is an end of the line); with no candidates it is the API's `unknown_station`. The tool never picks one when unsure.

**Results.** A tool's structured content is the API's JSON, field for field. `check_trip` adds `answered`: false exactly when the verdict is `not_known`. Its output schema follows the same switch as the answers: while the refund outlook is off it names neither `refund` nor a `cause` on what TfL said, so `tools/list` describes no more than `/trips` returns. The text content leads with the checker's plain message (the same words as the page), then the trip, then what the verdict means, then the JSON again for clients that read only text. A refusal is a tool error whose text is the API's message, followed by the API's error body (`{"detail": {"code": ..., "message": ...}}`, with `readings` for a clock time that happened twice).

### The rules the tools keep

- **Not known is an answer.** It comes back as a result with `answered: false`, the checker's reason and its plain message, never as an error and never as "not late". The tool description says to report it as not known, with its reason.
- **Verdicts mean what the page means.** `not_late_15` is "not 15 or more minutes over usual", not "on time"; `no_train` is "unclear", as the page puts it: no train was seen, so it is reported as neither late nor not late (no train in 90 minutes may mean severe disruption). Both are in the descriptions.
- **No refund decisions.** The tools say nothing about refunds beyond the API's own fields (none while the outlook is off). The description says the tool does not decide refunds and only TfL does, and a `late_15` answer's text ends with "Only TfL decides refunds."
- **Nothing the page would not do.** No line that is loaded but not shown, no change of trains inferred between lines, no time filled in when one is missing, no answer cached. Every refusal of the API comes back with its code: unknown line or station, the same station twice, an end of the line, no direct train, a time in the future or more than 28 days ago, a malformed time, a clock time that was skipped, and one that happened twice with its two readings.
- **The database unreachable is an error.** The tool error carries the API's `unavailable` message ("It may be waking up: try again in a minute"), or `busy` when every database slot stayed taken. Never a verdict.

### Transport and limits

- **Streamable HTTP, stateless, JSON only.** Each POST is answered with one JSON body; there are no sessions and no streams. A GET, which would open a stream, and every method but POST get 405 with `Allow: POST`. Every response carries `Cache-Control: no-store` and the service's security headers.
- **Host names.** Only `late.karshvashi.com`, `mtd-late.onrender.com` and local names (`localhost`, `127.0.0.1`, any port) are answered; another Host header gets 421, and an `Origin` other than the service's own gets 403. `LATE_MCP_ALLOWED_HOSTS` replaces the list. So an MCP client that runs in a web page on another site is refused: the check is the SDK's guard against DNS rebinding, a browser sends `Origin` only from a page, and clients that run outside a browser send none and are not affected. Allowing other origins would mean choosing which sites may call it from their visitors' browsers, which can be decided later.
- **Body cap.** A request body over 64 KB gets 413 before it is parsed. A tool call is a few hundred bytes.
- **Rate limits.** `/mcp` sits behind D82's limits like every other database path: each POST costs what a `/trips` request costs (one token per client and one from everyone's allowance), counts against the in-flight cap, and the tool code reads through the same database slots as the routes. A client over its limit gets the same 429 as the API.
- **A switch.** `LATE_MCP=0` (or `off`) removes the route, so `/mcp` answers 404, without a deploy: change the variable on Render and the service restarts. It is on by default.
- **Cold start.** The free service sleeps, and the free database scales to zero. The first call after a quiet spell may take about a minute, longer than some clients wait, or come back as `unavailable`. Clients should try again; the runbook says how to wake it before a demonstration.

### Privacy

The request log line for `/mcp` is the same as for any route: the route, the status, the time taken, the verdict of a `check_trip`, which header gave the client's address and whether a limit refused it. It never holds a tool argument, the question or the address. The SDK logs tool refusals (with their messages), rejected Host and Origin headers and session events at INFO and WARNING; the service holds the SDK's `mcp` loggers at ERROR, and its own tool code turns any unexpected failure into a plain tool error, logged by the exception's type alone. The SDK's OpenTelemetry calls go to the API package only: no exporter is installed, so nothing leaves the process. Nobody signs in, and no cookie or session id is set.

### The JSON API as a documented interface

`GET /lines`, `GET /lines/{line}/stations` and `GET /trips?line=&from=&to=&at=` are now a public interface, described in the README, which also lists any change to it. They and the tools share one contract:

- Fields may be added at any time. A client should ignore fields it does not know.
- A field is not removed, renamed or given a new meaning without a note in the README's list of changes first; for the tools, `serverInfo.version` (today `1`) goes up at the same time.
- The verdicts (`late_15`, `not_late_15`, `no_train`, `not_known`), the reasons for not known and the refusal codes are closed lists: a new one is a change under the rule above.
- `refund` and each `tfl_said` entry's `cause` appear only once ADR-023 is accepted and the outlook is switched on.
- There is no version in the path. If the contract ever has to break, the old paths keep their meaning and new ones are added beside them.

## Alternatives considered

- **A local stdio server that calls the JSON API.** No change to the service, and each user runs it themselves. But every user has to install and update it, and it would carry its own copy of the rules (names to ids, what each verdict means, not known as an answer), which could drift from the page. The endpoint keeps one copy, tested against the API.
- **A separate service.** Its own process and limits, and no new packages in the page's image. But a second free web service sleeps on its own, doubles the cold starts, needs its own database user and keep-awake pings, and would call the API over the network or duplicate the Checker. Not worth it for three read-only tools.
- **No endpoint.** The JSON API is enough for anyone who writes glue. But the glue is where the rules get lost, and the point of this record is that they are kept in one place.

## Consequences

- **More packages in the image.** The SDK brings `httpx2`, `sse-starlette`, `pyjwt`, `cryptography`, `jsonschema`, `opentelemetry-api` and a few more into the `late` group: its lock export goes from 18 packages to 36, a few of them for Windows only. The service used about 60 MB of memory on a local run, against the plan's 512 MB. Upgrades of the SDK need the image's smoke test, which now also initializes, lists the tools and calls `list_lines`.
- **The cold start** is now met by programs as well as people, and programs give up sooner. The runbook's check after a deploy wakes the service first.
- **Upkeep when answers gain fields.** A field added to `answer_json` must be added to the tools' output schema (`TripOut` in `mcp_server.py`); a test fails until it is. A field removed is a change under the contract above.
- **Anyone can call it.** The limits are D82's, so a client that floods `/mcp` is held like one that floods `/trips`; the runbook's "Under abuse" steps apply, and `LATE_MCP=0` turns the endpoint off on its own.
- **Revisit** when the SDK's 2.4 line is inside the lock's window (it adds nothing this needs), and if the 2026-07-28 protocol revision changes what stateless servers must do.
