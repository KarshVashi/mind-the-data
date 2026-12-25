"""The one plain page: a form and, once asked, the answer in sentences.

Server-rendered, with no script, no cookies and nothing fetched from
elsewhere. Every field has a label, and a verdict is always said in words,
never by colour alone. It never says a refund is owed: only TfL decides.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from math import floor
from urllib.parse import urlencode

from mtd_late.londontime import london, readings
from mtd_late.lookup import ASK_BACK, KIND_PLURAL, MINUTE, Answer, StationInfo, message

TITLE = "Was my train really late?"
NOTHING_LOADED = "No days are loaded yet, so there are no stations to pick. Check back later."
REFUNDS_URL = "https://tfl.gov.uk/how-to-pay/refunds"
METHOD_URL = (
    "https://github.com/KarshVashi/mind-the-data/blob/main/docs/methodology.md#late-trip-checker"
)
REFUND_NOTE = (
    "TfL may refund a Tube trip delayed by 15 minutes or more. It does not refund "
    "delays it says were outside its control, such as security alerts, customer "
    "incidents and bad weather, or planned works and strikes. Only TfL can decide."
)
# "Usual" is the middle of trips seen on other days, not a timetable, so the
# headings say "longer than usual" rather than "late".
HEADINGS = {
    "late_15": "Longer than usual by 15 minutes or more",
    "not_late_15": "Within 15 minutes of usual",
    "no_train": "No train seen",
    "not_known": "We cannot say",
}

STYLE = """\
:root { color-scheme: light dark; --ink: #1b1b1b; --paper: #ffffff; --line: #6b6b6b; }
@media (prefers-color-scheme: dark) { :root { --ink: #f2f2f2; --paper: #161616; --line: #a0a0a0; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--paper); color: var(--ink);
  font: 1.0625rem/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 38rem; margin: 0 auto; padding: 1rem 1rem 3rem; }
h1 { font-size: 1.6rem; line-height: 1.2; margin: 1rem 0 0.5rem; }
h2 { font-size: 1.25rem; margin: 0 0 0.5rem; }
.field { margin: 0 0 1rem; }
label { display: block; font-weight: 600; margin-bottom: 0.25rem; }
select, input, button { font: inherit; width: 100%; padding: 0.6rem; border: 2px solid var(--line);
  border-radius: 0.3rem; background: var(--paper); color: var(--ink); }
button { width: auto; font-weight: 600; cursor: pointer; }
:focus-visible { outline: 3px solid #1d70b8; outline-offset: 2px; }
.answer, .problem { border: 3px solid var(--line); border-left-width: 0.75rem; border-radius: 0.3rem;
  padding: 0.75rem 1rem; margin: 1.5rem 0; }
.answer.late_15 { border-color: #b3261e; }
.answer.not_late_15 { border-color: #2e7d32; }
.small, footer { font-size: 0.9375rem; }
footer { border-top: 1px solid var(--line); margin-top: 2rem; padding-top: 1rem; }
"""


@dataclass(frozen=True)
class Problem:
    """Something to say instead of an answer: a refused question or an outage."""

    message: str
    readings: tuple[datetime, ...] = ()


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _clock(moment: datetime) -> str:
    return f"{london(moment):%H:%M}"


def _zone(moment: datetime) -> str:
    return "British Summer Time" if london(moment).utcoffset() else "Greenwich Mean Time"


def _asked_clock(moment: datetime) -> str:
    """The asked time, naming the zone in the hour that happens twice in October."""
    local = london(moment).replace(tzinfo=None)
    if len(readings(local)) > 1:
        return f"{_clock(moment)} {_zone(moment)}"
    return _clock(moment)


def _form_value(at: str | None) -> str:
    """The asked time as the time field shows it: London wall-clock time, no offset."""
    if not at:
        return ""
    try:
        parsed = datetime.fromisoformat(at.strip())
    except ValueError:
        return at
    if parsed.tzinfo is None:
        return at
    try:
        return f"{london(parsed):%Y-%m-%dT%H:%M}"
    except OverflowError:
        return at


def _day(moment: datetime, now: datetime) -> str:
    local = london(moment)
    text = f"{local:%A} {local.day} {local:%B}"
    return text if local.year == london(now).year else f"{text} {local.year}"


def _whole_minutes(span: timedelta) -> int:
    return floor(span / MINUTE)


def _date(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def _options(stations: Sequence[StationInfo], chosen: str | None) -> str:
    rows = ['<option value="">Choose a station</option>']
    for station in sorted(stations, key=lambda s: s.name):
        if station.is_terminus:
            continue
        selected = " selected" if station.station_id == chosen else ""
        rows.append(
            f'<option value="{_e(station.station_id)}"{selected}>{_e(station.name)}</option>'
        )
    return "\n".join(rows)


def _form(
    lines: Sequence[str],
    line_id: str | None,
    stations: Sequence[StationInfo],
    from_id: str | None,
    to_id: str | None,
    at: str | None,
    now: datetime,
) -> str:
    local_now = london(now)
    # The same moment the server refuses before, which across a clock change
    # is not the same wall-clock time 28 days ago.
    earliest = london(now - ASK_BACK)
    line_options = "\n".join(
        f'<option value="{_e(line)}"{" selected" if line == line_id else ""}>'
        f"{_e(line.title())}</option>"
        for line in lines
    )
    ends = sorted(s.name for s in stations if s.is_terminus)
    ends_note = (
        f'<p class="small">Trips that start or end at an end of the line '
        f"({_e(', '.join(ends))}) are not covered yet.</p>"
        if ends
        else ""
    )
    return f"""<form method="get" action="/">
<div class="field"><label for="line">Line</label>
<select id="line" name="line" required>
{line_options}
</select></div>
<div class="field"><label for="from">From</label>
<select id="from" name="from" required>
{_options(stations, from_id)}
</select></div>
<div class="field"><label for="to">To</label>
<select id="to" name="to" required>
{_options(stations, to_id)}
</select></div>
<div class="field"><label for="at">Date and time you started (London time)</label>
<input id="at" name="at" type="datetime-local" required value="{_e(_form_value(at))}"
 min="{earliest:%Y-%m-%dT%H:%M}" max="{local_now:%Y-%m-%dT%H:%M}"></div>
<button type="submit">Check this trip</button>
</form>
{ends_note}"""


def _said(result: Answer) -> str:
    parts: list[str] = []
    if len(result.tfl_said) == 1:
        only = result.tfl_said[0]
        words = only.status or "No status"
        if only.reason:
            words = f"{words}: {only.reason}"
        parts.append(f"<p>At the time, TfL said: &#8220;{_e(words)}&#8221;</p>")
    elif result.tfl_said:
        items = []
        for said in result.tfl_said:
            words = said.status or "No status"
            if said.reason:
                words = f"{words}: {said.reason}"
            items.append(
                f"<li>From {_clock(max(said.starts_at, result.asked_at))}: "
                f"&#8220;{_e(words)}&#8221;</li>"
            )
        parts.append("<p>At the time, TfL said:</p>\n<ul>\n" + "\n".join(items) + "\n</ul>")
    if result.status_not_recorded:
        parts.append(
            "<p>TfL&#8217;s status was not recorded for part of that time.</p>"
            if result.tfl_said
            else "<p>We have no record of what TfL said at the time.</p>"
        )
    return "\n".join(parts)


def _answer(result: Answer, now: datetime) -> str:
    asked = (
        f"<p>You asked about {_e(result.from_station.name)} to {_e(result.to_station.name)} "
        f"at {_asked_clock(result.asked_at)} on {_e(_day(result.asked_at, now))}.</p>"
    )
    lines = [asked]
    # Whole minutes, rounded down like the verdict, and usual shown as took
    # less the minutes late, so the figures on the page add up to the verdict.
    took = None if result.took is None else _whole_minutes(result.took)
    if result.arrived_at is not None and took is not None:
        lines.append(
            f"<p>The first train to complete the trip got there at {_clock(result.arrived_at)}, "
            f"{took} minutes after the time you gave.</p>"
        )
    if took is not None and result.usual is not None and result.late_minutes is not None:
        usual = took - result.late_minutes
        if result.verdict == "late_15":
            tail = f"so this was <strong>about {result.late_minutes} minutes longer than usual</strong>."
        elif result.late_minutes <= 0:
            tail = "so this was no longer than usual."
        else:
            tail = (
                f"so this was about {result.late_minutes} minutes longer than usual, "
                "within 15 minutes of usual."
            )
        kinds = KIND_PLURAL.get(result.day_kind or "", "days")
        lines.append(
            f"<p>At that time of day the trip usually takes about {usual} minutes, {tail}</p>"
        )
        lines.append(
            f'<p class="small">&#8220;Usually&#8221; is the middle time of '
            f"{result.compared_days} other {kinds} in the last 8 weeks.</p>"
        )
    else:
        lines.append(f"<p>{_e(message(result))}</p>")
    if result.verdict == "no_train":
        lines.append(
            "<p>That can also happen when TfL&#8217;s boards did not show a train that ran, "
            "so it does not prove that none did.</p>"
        )
    lines.append(_said(result))
    if result.strike_day:
        lines.append(
            "<p>A strike was called for this day. TfL does not refund delays caused by strikes.</p>"
        )
    if result.verdict == "late_15":
        lines.append(
            f'<p>{_e(REFUND_NOTE)} See <a href="{REFUNDS_URL}">TfL&#8217;s refunds page</a>.</p>'
        )
    if result.data_to is not None:
        lines.append(
            '<p class="small">Train times are estimates from TfL&#8217;s arrival boards, '
            f"to about a minute. Data runs to {_e(_date(result.data_to))}.</p>"
        )
    body = "\n".join(line for line in lines if line)
    return (
        f'<section class="answer {_e(result.verdict)}" aria-labelledby="verdict">\n'
        f'<h2 id="verdict">{_e(HEADINGS[result.verdict])}</h2>\n{body}\n</section>'
    )


def _problem(problem: Problem, question: dict[str, str]) -> str:
    body = f"<p>{_e(problem.message)}</p>"
    if problem.readings:
        links = []
        for reading in problem.readings:
            query = urlencode({**question, "at": london(reading).isoformat(timespec="minutes")})
            links.append(f'<li><a href="/?{_e(query)}">{_clock(reading)} {_zone(reading)}</a></li>')
        body += "\n<ul>\n" + "\n".join(links) + "\n</ul>"
    return f'<section class="problem" aria-labelledby="problem">\n<h2 id="problem">Sorry</h2>\n{body}\n</section>'


def render(
    *,
    now: datetime,
    lines: Sequence[str] = (),
    line_id: str | None = None,
    stations: Sequence[StationInfo] = (),
    from_id: str | None = None,
    to_id: str | None = None,
    at: str | None = None,
    result: Answer | None = None,
    problem: Problem | None = None,
) -> str:
    if problem is not None:
        question = {"line": line_id or "", "from": from_id or "", "to": to_id or ""}
        outcome = _problem(problem, question)
    elif result is not None:
        outcome = _answer(result, now)
    else:
        outcome = ""
    if lines:
        form = _form(lines, line_id, stations, from_id, to_id, at, now)
    elif problem is None:
        # No lines means no first load yet, not an outage: an outage always carries a problem.
        form = f"<p>{NOTHING_LOADED}</p>"
    else:
        form = ""
    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE}</title>
<link rel="stylesheet" href="/style.css">
</head>
<body>
<main>
<h1>{TITLE}</h1>
<p>Pick two stations on one line and the time you set off, in the last 28 days.
We compare how long the trip took, wait included, with how long it usually takes at that
time of day.</p>
{form}
{outcome}
<footer>
<p>Powered by TfL Open Data. Not affiliated with Transport for London.</p>
<p>No accounts or cookies. This service does not store questions or log addresses;
its host may keep request logs of its own. <a href="{METHOD_URL}">How this works</a>.</p>
</footer>
</main>
</body>
</html>
"""
