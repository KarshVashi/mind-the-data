"""The one page: a form and, once asked, the answer as a word, figures and sentences.

Server-rendered, with no script, no cookies, no inline styles and nothing
fetched from elsewhere, so the content security policy can stay strict. Every
field has a label. The verdict sets the page's colour, but is always said in a
word as well, never by colour alone. It never says a refund is owed: only TfL
decides, so a long trip gets an outlook read from the reason TfL gave, said as
this checker's reading.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from html import escape
from math import floor
from pathlib import Path
from urllib.parse import urlencode

from mtd_late.causes import RefundOutlook
from mtd_late.londontime import london, readings
from mtd_late.lookup import (
    ASK_BACK,
    KIND_PLURAL,
    MINUTE,
    Answer,
    LineInfo,
    StationInfo,
    message,
)

TITLE = "Was my train really late?"
NOTHING_LOADED = "No days are loaded yet, so there are no stations to pick. Check back later."
REFUNDS_URL = "https://tfl.gov.uk/how-to-pay/refunds"
# Share previews need absolute addresses: LinkedIn and others fetch the image
# from the public site, whichever host rendered the page.
SITE_URL = "https://late.karshvashi.com"
SHARE_IMAGE = "/share.png"
SHARE_PNG = (Path(__file__).parent / "share.png").read_bytes()
# Named by content like the style sheet, so a new picture reaches new link fetches.
SHARE_IMAGE_HREF = f"{SHARE_IMAGE}?v={sha256(SHARE_PNG).hexdigest()[:12]}"
SHARE_ALT = "Was my train really late? A trip checker that answers yes or no."
DESCRIPTION = (
    "Pick a Tube line, two stations and the time you set off. It checks the trains TfL's own "
    "arrival boards showed and says whether your trip took 15 minutes or more longer "
    "than usual."
)
METHOD_URL = (
    "https://github.com/KarshVashi/mind-the-data/blob/main/docs/methodology.md#late-trip-checker"
)
# D81's refund note, for a late answer while the refund outlook is off (ADR-023).
REFUND_NOTE = (
    "TfL may refund a Tube trip delayed by 15 minutes or more. It does not refund "
    "delays it says were outside its control, such as security alerts, customer "
    "incidents and bad weather, or planned works and strikes. Only TfL can decide."
)
REFUND_WORDS = {"likely": "Likely", "unlikely": "Unlikely", "unclear": "Hard to say"}
REFUND_HOW = (
    "This is our reading of the reason TfL gave at the time, not TfL&#8217;s decision: "
    "TfL checks its own records and refunds only delays within its control, never "
    "planned works or strikes. To claim, sign in to your TfL account, open your journey "
    "history, pick this journey and ask for a delay refund, within 28 days. Some "
    "refunds are paid without a claim after about 48 hours."
)
# "Usual" is the middle of trips seen on other days, not a timetable, so the
# headings say "longer than usual" rather than "late".
HEADINGS = {
    "late_15": "Longer than usual by 15 minutes or more",
    "not_late_15": "Within 15 minutes of usual",
    "no_train": "No train seen",
    "not_known": "We cannot say",
}
# The answer to the page's question, said in a word as well as by colour.
QUESTION = "15 minutes or more longer than usual?"
WORDS = {"late_15": "Yes", "not_late_15": "No", "no_train": "Unclear", "not_known": "Not known"}

STYLE = """\
:root {
  color-scheme: light dark;
  --ink: #14161a; --muted: #5b616b; --paper: #f4f5f7; --card: #ffffff; --edge: #d9dce1;
  --field: #ffffff; --accent: #1f4fd1; --accent-ink: #ffffff; --tint: #eef2fd;
  --late: #c0362c; --late-tint: #fdeeed; --ok: #1f7a45; --ok-tint: #e9f6ee;
  --unclear: #8a5a00; --unclear-tint: #fbf3e2; --radius: 1rem;
}
@media (prefers-color-scheme: dark) {
  :root {
    --ink: #eceef1; --muted: #a3a9b3; --paper: #0f1114; --card: #181b20; --edge: #2c3139;
    --field: #111317; --accent: #7aa2ff; --accent-ink: #0b0d10; --tint: #18213a;
    --late: #ff7a6e; --late-tint: #3a1715; --ok: #5fd08f; --ok-tint: #12301f;
    --unclear: #f0b54a; --unclear-tint: #33270f;
  }
}
body.v-late_15 { --accent: var(--late); --tint: var(--late-tint); }
body.v-not_late_15 { --accent: var(--ok); --tint: var(--ok-tint); }
body.v-no_train, body.v-not_known, body.v-problem { --accent: var(--unclear); --tint: var(--unclear-tint); }
* { box-sizing: border-box; }
body { margin: 0; background: var(--paper); color: var(--ink);
  font: 1rem/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  border-top: 0.375rem solid var(--accent); }
main { max-width: 42rem; margin: 0 auto; padding: 2rem 1.25rem 3rem; }
header { margin-bottom: 1.5rem; }
.eyebrow { margin: 0; font-size: 0.8125rem; font-weight: 700; letter-spacing: 0.08em;
  text-transform: uppercase; color: var(--accent); }
h1 { font-size: clamp(1.75rem, 4vw, 2.4rem); line-height: 1.1; letter-spacing: -0.02em;
  margin: 0.35rem 0 0.6rem; }
.lead { margin: 0; color: var(--muted); font-size: 1.0625rem; }
h2 { font-size: 1.125rem; margin: 0 0 1rem; }
.card { background: var(--card); border: 1px solid var(--edge); border-radius: var(--radius);
  padding: 1.25rem; margin: 0 0 1.25rem; box-shadow: 0 1px 2px rgb(0 0 0 / 0.04); }
.pair { display: grid; gap: 0 1rem; }
@media (min-width: 34rem) { .pair { grid-template-columns: 1fr 1fr; } }
.field { margin: 0 0 1rem; }
label { display: block; font-size: 0.875rem; font-weight: 600; margin-bottom: 0.35rem; }
select, input { font: inherit; width: 100%; padding: 0.7rem 0.8rem; border: 1px solid var(--edge);
  border-radius: 0.6rem; background: var(--field); color: var(--ink); }
button { font: inherit; font-weight: 700; border: 0; border-radius: 0.6rem; cursor: pointer;
  padding: 0.75rem 1.4rem; background: var(--accent); color: var(--accent-ink); }
button:hover { filter: brightness(1.08); }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
.answer { border: 2px solid var(--accent); background: var(--card); padding: 0; overflow: hidden; }
.verdict { background: var(--tint); padding: 1.25rem; display: grid; gap: 0.25rem; }
.question { margin: 0; font-size: 0.875rem; font-weight: 600; color: var(--muted); }
.word { margin: 0; font-size: clamp(2.5rem, 9vw, 3.5rem); font-weight: 800; line-height: 1;
  letter-spacing: -0.03em; color: var(--accent); }
.verdict h2 { margin: 0.25rem 0 0; font-size: 1.25rem; }
.trip { margin: 0; color: var(--muted); }
.body { padding: 1.25rem; }
.stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.5rem; margin: 0 0 1.25rem; }
.stat { border: 1px solid var(--edge); border-radius: 0.75rem; padding: 0.6rem 0.7rem; min-width: 0; }
.stat span { display: block; font-size: 0.8125rem; color: var(--muted); }
.stat strong { display: block; font-size: clamp(1.1rem, 5vw, 1.5rem); line-height: 1.2; white-space: nowrap;
  font-variant-numeric: tabular-nums; }
.stat.diff strong { color: var(--accent); }
.bars { margin: 0 0 1.25rem; display: grid; gap: 0.5rem; }
.bar { display: grid; grid-template-columns: 4.5rem 1fr; align-items: center; gap: 0.5rem;
  font-size: 0.8125rem; color: var(--muted); }
.track { position: relative; height: 0.75rem; border-radius: 1rem; background: var(--paper); }
.fill { position: absolute; inset: 0 auto 0 0; border-radius: 1rem; background: var(--muted); opacity: 0.55; }
.bar.took .fill { background: var(--accent); opacity: 1; }
.mark { position: absolute; top: -0.3rem; bottom: -0.3rem; width: 2px; background: var(--ink); }
.marknote { font-size: 0.8125rem; color: var(--muted); margin: 0; }
.problem { border-left: 0.375rem solid var(--accent); }
.problem h2 { color: var(--accent); }
.small { font-size: 0.875rem; color: var(--muted); }
.refund { border-top: 1px solid var(--edge); margin-top: 1.25rem; padding-top: 1rem; }
.refund h3 { margin: 0; font-size: 0.875rem; font-weight: 600; color: var(--muted); }
.refund .outlook { margin: 0.15rem 0 0.4rem; font-size: 1.5rem; font-weight: 800; }
.refund.likely .outlook { color: var(--ok); }
.refund.unlikely .outlook { color: var(--muted); }
.refund.unclear .outlook { color: var(--unclear); }
.lines { display: grid; grid-template-columns: 1fr auto; gap: 0 0.75rem; align-items: end;
  margin: 0 0 1rem; }
.lines .field { margin: 0; }
button.quiet { background: var(--tint); color: var(--ink); border: 1px solid var(--edge); }
a { color: var(--accent); }
footer { margin-top: 2rem; font-size: 0.875rem; color: var(--muted); }
footer p { margin: 0.35rem 0; }
"""
# The content security policy allows no style attributes, so bar lengths are
# classes: one per whole percent, for the fill's width and the mark's place.
STYLE += "".join(f".w{n} {{ width: {n}%; }}\n.at{n} {{ left: {n}%; }}\n" for n in range(101))

# Browsers keep the style sheet for a day. Naming it by its content means a new
# design reaches them at once, instead of old styles meeting new markup.
STYLE_VERSION = sha256(STYLE.encode()).hexdigest()[:12]
STYLE_HREF = f"/style.css?v={STYLE_VERSION}"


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


def _on_line(result: Answer) -> str:
    """Names the line (' on the Central line'), because stations such as Bank and Stratford sit on more than one."""
    return f" on the {result.line_name}" if result.line_name else ""


def _whole_minutes(span: timedelta) -> int:
    return floor(span / MINUTE)


def _minutes(count: int) -> str:
    return f"{count} minute" if count == 1 else f"{count} minutes"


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
    lines: Sequence[LineInfo],
    line_id: str | None,
    stations: Sequence[StationInfo],
    from_id: str | None,
    to_id: str | None,
    at: str | None,
    now: datetime,
    heading: str = "Check a trip",
) -> str:
    local_now = london(now)
    # The same moment the server refuses before, which across a clock change
    # is not the same wall-clock time 28 days ago.
    earliest = london(now - ASK_BACK)
    line_options = "\n".join(
        f'<option value="{_e(line.line_id)}"{" selected" if line.line_id == line_id else ""}>'
        f"{_e(line.name)}</option>"
        for line in lines
    )
    chosen = next((line for line in lines if line.line_id == line_id), None)
    # Without script the station lists cannot follow the line, so changing line
    # is its own small form; the trip form carries the line it was drawn for.
    line_picker = (
        f"""<form class="lines" method="get" action="/">
<div class="field"><label for="line">Line</label>
<select id="line" name="line" required>
{line_options}
</select></div>
<button type="submit" class="quiet">Show stations</button>
</form>"""
        if len(lines) > 1
        else ""
    )
    line_field = (
        f'<input type="hidden" name="line" value="{_e(line_id)}">'
        if len(lines) > 1
        else f"""<div class="field"><label for="line">Line</label>
<select id="line" name="line" required>
{line_options}
</select></div>"""
    )
    stations_note = (
        f'<p class="small">Stations on the {_e(chosen.label)}.</p>'
        if chosen is not None and len(lines) > 1
        else ""
    )
    ends = sorted(s.name for s in stations if s.is_terminus)
    ends_note = (
        f'<p class="small">Trips that start or end at an end of the line '
        f"({_e(', '.join(ends))}) are not covered yet.</p>"
        if ends
        else ""
    )
    return f"""<section class="card" aria-labelledby="form-heading">
<h2 id="form-heading">{_e(heading)}</h2>
{line_picker}
<form method="get" action="/">
{line_field}
{stations_note}
<div class="pair">
<div class="field"><label for="from">From</label>
<select id="from" name="from" required>
{_options(stations, from_id)}
</select></div>
<div class="field"><label for="to">To</label>
<select id="to" name="to" required>
{_options(stations, to_id)}
</select></div>
</div>
<div class="field"><label for="at">Date and time you started (London time)</label>
<input id="at" name="at" type="datetime-local" required value="{_e(_form_value(at))}"
 min="{earliest:%Y-%m-%dT%H:%M}" max="{local_now:%Y-%m-%dT%H:%M}"></div>
<button type="submit">Check this trip</button>
{ends_note}
</form>
</section>"""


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


def _refund(outlook: RefundOutlook) -> str:
    return (
        f'<div class="refund {_e(outlook.outlook)}">\n'
        "<h3>Refund from TfL?</h3>\n"
        f'<p class="outlook">{_e(REFUND_WORDS[outlook.outlook])}</p>\n'
        f"<p>{_e(outlook.because)}</p>\n"
        f'<p class="small">{REFUND_HOW} See <a href="{REFUNDS_URL}">TfL&#8217;s refunds '
        "page</a>.</p>\n</div>"
    )


def _answer(result: Answer, now: datetime) -> str:
    asked = (
        f'<p class="trip">You asked about {_e(result.from_station.name)} to '
        f"{_e(result.to_station.name)}{_e(_on_line(result))} at {_asked_clock(result.asked_at)} on "
        f"{_e(_day(result.asked_at, now))}.</p>"
    )
    lines: list[str] = []
    figures = ""
    # Whole minutes, rounded down like the verdict, and usual shown as took
    # less the minutes late, so the figures on the page add up to the verdict.
    took = None if result.took is None else _whole_minutes(result.took)
    if result.arrived_at is not None and took is not None:
        lines.append(
            f"<p>The first train to complete the trip got there at {_clock(result.arrived_at)}, "
            f"{_minutes(took)} after the time you gave.</p>"
        )
    if took is not None and result.usual is not None and result.late_minutes is not None:
        usual = took - result.late_minutes
        figures = _figures(took, usual, result.late_minutes)
        if result.verdict == "late_15":
            tail = f"so this was <strong>about {_minutes(result.late_minutes)} longer than usual</strong>."
        elif result.late_minutes <= 0:
            tail = "so this was no longer than usual."
        else:
            tail = (
                f"so this was about {_minutes(result.late_minutes)} longer than usual, "
                "within 15 minutes of usual."
            )
        kinds = KIND_PLURAL.get(result.day_kind or "", "days")
        lines.append(
            f"<p>At that time of day the trip usually takes about {_minutes(usual)}, {tail}</p>"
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
    if result.strike_day and result.refund is None:
        lines.append(
            "<p>A strike was called for this day. TfL does not refund delays caused by strikes.</p>"
        )
    if result.refund is not None:
        lines.append(_refund(result.refund))
    elif result.verdict == "late_15":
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
        f'<section class="card answer {_e(result.verdict)}" aria-labelledby="verdict">\n'
        f'<div class="verdict">\n<p class="question">{_e(QUESTION)}</p>\n'
        f'<p class="word">{_e(WORDS[result.verdict])}</p>\n'
        f'<h2 id="verdict">{_e(HEADINGS[result.verdict])}</h2>\n{asked}\n</div>\n'
        f'<div class="body">\n{figures}\n{body}\n</div>\n</section>'
    )


def _figures(took: int, usual: int, longer: int) -> str:
    """Took, usual and the difference as tiles, and both times as bars against the 15-minute mark."""
    if longer > 0:
        difference = f"+{longer} min"
    elif longer == 0:
        difference = "None"
    else:
        difference = f"&#8722;{-longer} min"
    scale = max(took, usual + 15, 1) * 1.1

    def percent(minutes: int) -> int:
        return min(100, round(max(minutes, 0) / scale * 100))

    mark = f"at{percent(usual + 15)}"

    return f"""<div class="stats">
<div class="stat"><span>Took</span><strong>{took} min</strong></div>
<div class="stat"><span>Usual</span><strong>{usual} min</strong></div>
<div class="stat diff"><span>Difference</span><strong>{difference}</strong></div>
</div>
<div class="bars" aria-hidden="true">
<div class="bar took"><span>This trip</span><div class="track"><div class="fill w{percent(took)}"></div><div class="mark {mark}"></div></div></div>
<div class="bar"><span>Usual</span><div class="track"><div class="fill w{percent(usual)}"></div><div class="mark {mark}"></div></div></div>
<p class="marknote">The line on each bar is 15 minutes over usual.</p>
</div>"""


def _problem(problem: Problem, question: dict[str, str]) -> str:
    body = f"<p>{_e(problem.message)}</p>"
    if problem.readings:
        links = []
        for reading in problem.readings:
            query = urlencode({**question, "at": london(reading).isoformat(timespec="minutes")})
            links.append(f'<li><a href="/?{_e(query)}">{_clock(reading)} {_zone(reading)}</a></li>')
        body += "\n<ul>\n" + "\n".join(links) + "\n</ul>"
    return f'<section class="card problem" aria-labelledby="problem">\n<h2 id="problem">Sorry</h2>\n{body}\n</section>'


def _share_text(result: Answer | None, now: datetime) -> str:
    """What a shared link says: the verdict for an answer, else what the page does."""
    if result is None or result.verdict not in ("late_15", "not_late_15"):
        return DESCRIPTION
    trip = (
        f"{result.from_station.name} to {result.to_station.name}{_on_line(result)} at "
        f"{_asked_clock(result.asked_at)} on {_day(result.asked_at, now)}"
    )
    text = f"{WORDS[result.verdict]}. {trip}: {HEADINGS[result.verdict].lower()}"
    if result.took is not None and result.late_minutes is not None:
        took = _whole_minutes(result.took)
        text += f" (took {_minutes(took)}, usually {_minutes(took - result.late_minutes)})"
    return text + "."


def _share(result: Answer | None, now: datetime) -> str:
    # No og:url: it would send a shared answer's preview to the front page.
    text = _e(_share_text(result, now))
    image = f"{SITE_URL}{SHARE_IMAGE_HREF}"
    return "\n".join(
        (
            f'<meta name="description" content="{text}">',
            '<meta property="og:type" content="website">',
            '<meta property="og:site_name" content="Was my train really late?">',
            f'<meta property="og:title" content="{TITLE}">',
            f'<meta property="og:description" content="{text}">',
            f'<meta property="og:image" content="{image}">',
            '<meta property="og:image:width" content="1200">',
            '<meta property="og:image:height" content="630">',
            f'<meta property="og:image:alt" content="{SHARE_ALT}">',
            '<meta name="twitter:card" content="summary_large_image">',
        )
    )


LEAD = (
    "Pick two stations on one line and the time you set off, in the last 28 days. "
    "We compare how long the trip took, wait included, with how long it usually takes at that "
    "time of day."
)
LEAD_WITH_LINES = (
    "Pick a line, then two stations on it and the time you set off, in the last 28 days. "
    "We compare how long the trip took, wait included, with how long it usually takes at that "
    "time of day."
)


def render(
    *,
    now: datetime,
    lines: Sequence[LineInfo] = (),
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
        heading = "Check another trip" if result is not None else "Check a trip"
        form = _form(lines, line_id, stations, from_id, to_id, at, now, heading)
    elif problem is None:
        # No lines means no first load yet, not an outage: an outage always carries a problem.
        form = f'<p class="card">{NOTHING_LOADED}</p>'
    else:
        form = ""
    # The verdict sets the page's accent, so the whole page leans the way the answer does.
    share = _share(result, now)
    tone = result.verdict if result is not None else ("problem" if problem is not None else "")
    body_class = f' class="v-{_e(tone)}"' if tone else ""
    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE}</title>
{share}
<link rel="stylesheet" href="{STYLE_HREF}">
</head>
<body{body_class}>
<main>
<header>
<p class="eyebrow">Tube trip checker</p>
<h1>{TITLE}</h1>
<p class="lead">{LEAD_WITH_LINES if len(lines) > 1 else LEAD}</p>
</header>
{outcome}
{form}
<footer>
<p>Powered by TfL Open Data. Not affiliated with Transport for London.</p>
<p>No accounts or cookies. This service does not store questions or log addresses;
its host may keep request logs of its own. <a href="{METHOD_URL}">How this works</a>.</p>
</footer>
</main>
</body>
</html>
"""
