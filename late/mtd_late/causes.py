"""The cause TfL named, and what it suggests about a refund.

The cause follows D74's rule (int_status_causes): of the patterns in seed
disruption_cause_patterns that match the folded, lower-cased reason, the one
whose match starts first wins, and the priority number breaks a tie. D74 reads
each minute's own reason; the load cuts status runs where the reason changes,
so each stored stretch has one reason, and works out its cause there, so the
web image needs no seed files. Each load works the causes out again for every
stored reason, so an edit to the seed reaches days already loaded.

Whether a cause is within TfL's control is TfL's decision on each claim, and
TfL publishes no list. CONTROL is this checker's reading of the cause's name,
kept deliberately narrow: only causes that are plainly TfL's own equipment,
trains or staff count as within its control, and only causes that are plainly
someone or something else count as outside it. Everything else is unclear.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Control = Literal["tfl", "outside", "planned", "unclear"]
Outlook = Literal["likely", "unlikely", "unclear"]

# The cause and the outlook wait for ADR-023 to be accepted. Until then answers
# carry neither, and the page keeps D81's refund note. LATE_REFUND_OUTLOOK=1
# shows them, on a local or preview service only.
SHOW_REFUND_OUTLOOK = False

NO_CAUSE = "No cause given"
# Trino's \s (Joni): the folding must match int_status_causes character for character.
_SPACES = re.compile(r"[ \t\n\x0b\f\r]+")
# TfL never refunds delays caused by strikes, and the D74 patterns have no strike cause.
# TfL's wordings: "strike action", "industrial action", "a strike", "due to strikes".
# A lightning strike and a bridge strike (a vehicle hitting a bridge) are not
# strikes, and a strike that was called off or suspended did not happen.
_STRIKE = re.compile(
    r"(^|[^a-z])(?<!lightning )(?<!bridge )(strike action|industrial action|strikes?)([^a-z]|$)"
)
_CALLED_OFF = re.compile(
    r"(strike action|industrial action|strikes?) (has |have |is |are |was |were )?(now )?"
    r"(been )?(called off|suspended|cancelled|canceled|postponed|averted)"
)
# D69's overrun patterns (seed planned_works_reasons, signal overrun): works that
# ran late are TfL's own failure, even when TfL files them as planned.
OVERRUN_PATTERNS = (
    "(^|[^a-z])over[- ]?run",
    "(^|[^a-z])overran([^a-z]|$)",
    "(^|[^a-z])late finish",
    "(^|[^a-z])finish(es|ed|ing)? late([^a-z]|$)",
    "(^|[^a-z])taking longer than (expected|planned)",
    "(^|[^a-z])later than (expected|planned)",
    "(^|[^a-z])not (yet )?(been )?(completed|finished)([^a-z]|$)",
    "(^|[^a-z])not (yet )?complete([^a-z]|$)",
    "(^|[^a-z])(will|would) not be (completed|finished)([^a-z]|$)",
    "(^|[^a-z])taking longer to (complete|finish)([^a-z]|$)",
)
_OVERRUN = re.compile("|".join(f"(?:{pattern})" for pattern in OVERRUN_PATTERNS))

CONTROL: dict[str, Control] = {
    "Signal failures": "tfl",
    "Points failures": "tfl",
    "Faulty trains": "tfl",
    "Track faults": "tfl",
    "Staff unavailable": "tfl",
    "Platform screen door faults": "tfl",
    "Track inspections": "tfl",
    # Planned works are planned; an overrun is TfL's own works running late.
    "Engineering works and overruns": "tfl",
    "Planned service changes": "planned",
    "Customer incidents and illness": "outside",
    "People, animals or objects on the track": "outside",
    "Emergency services and security alerts": "outside",
    "Flooding and weather": "outside",
    "Road and bridge incidents": "outside",
    # Symptoms, or causes that can be either: the words do not say whose.
    "Train cancellations": "unclear",
    "Late running": "unclear",
    "Congestion from other lines": "unclear",
    "Power and electrical faults": "unclear",
    "Fire alerts and fires": "unclear",
    NO_CAUSE: "unclear",
}


@dataclass(frozen=True)
class Pattern:
    cause: str
    regex: re.Pattern[str]
    priority: int


def compile_patterns(rows: Sequence[dict[str, str]]) -> tuple[Pattern, ...]:
    """The seed's rows (cause, pattern, priority) as compiled patterns."""
    return tuple(
        Pattern(row["cause"], re.compile(row["pattern"]), int(row["priority"])) for row in rows
    )


def fold(reason: str | None) -> str:
    """int_status_causes' reason_text: pipes to spaces, whitespace folded, lower case, padded."""
    text = _SPACES.sub(" ", (reason or "").replace("|", " ")).strip().lower()
    return f" {text} "


def cause_of(reason: str | None, patterns: Sequence[Pattern]) -> str:
    """The cause the reason names first, or NO_CAUSE."""
    text = fold(reason)
    found: list[tuple[int, int, str]] = []
    for pattern in patterns:
        match = pattern.regex.search(text)
        if match is not None:
            found.append((match.start(), pattern.priority, pattern.cause))
    return min(found)[2] if found else NO_CAUSE


def names_a_strike(reason: str | None) -> bool:
    text = fold(reason)
    return _STRIKE.search(text) is not None and _CALLED_OFF.search(text) is None


def names_an_overrun(reason: str | None) -> bool:
    return _OVERRUN.search(fold(reason)) is not None


@dataclass(frozen=True)
class Disruption:
    """One stretch of what TfL said during the trip, as the refund outlook reads it."""

    status: str | None
    reason: str | None
    cause: str | None
    is_planned: bool | None


@dataclass(frozen=True)
class RefundOutlook:
    outlook: Outlook
    because: str
    refund_minutes: int | None


def _is_disruption(said: Disruption) -> bool:
    return bool(said.status) and (said.status or "").strip().lower() != "good service"


def _control(said: Disruption) -> Control:
    if names_a_strike(said.reason):
        return "outside"
    if said.is_planned and not names_an_overrun(said.reason):
        return "planned"
    return CONTROL.get(said.cause or NO_CAUSE, "unclear")


def _named(causes: Sequence[str]) -> str:
    """Causes for a sentence. Semicolons between three or more, because one cause's
    name ("People, animals or objects on the track") has a comma of its own."""
    words = [c.lower() for c in dict.fromkeys(causes)]
    if len(words) == 1:
        return words[0]
    if len(words) == 2:
        return f"{words[0]} and {words[1]}"
    return "; ".join(words[:-1]) + "; and " + words[-1]


def refund_outlook(
    *,
    late_minutes: int,
    refund_minutes: int | None,
    line_name: str,
    strike_day: bool,
    said: Sequence[Disruption],
    status_not_recorded: bool,
) -> RefundOutlook:
    """How a refund claim looks for a trip that took 15 minutes or more longer than usual.

    Never a decision: TfL decides, and compares with its own journey times.
    """

    def outlook(kind: Outlook, because: str) -> RefundOutlook:
        return RefundOutlook(kind, because, refund_minutes)

    # First, so a strike day always says so, whatever the line's refund rule.
    if strike_day:
        return outlook(
            "unlikely",
            "A strike was called for this day, and TfL doesn't refund delays caused by strikes.",
        )
    if refund_minutes is None:
        return outlook("unclear", f"We don't know TfL's refund rule for the {line_name}.")
    if late_minutes < refund_minutes:
        return outlook(
            "unlikely",
            f"On the {line_name}, TfL refunds only delays of {refund_minutes} minutes or more.",
        )
    disruptions = [s for s in said if _is_disruption(s)]
    if any(names_a_strike(s.reason) for s in disruptions):
        return outlook(
            "unlikely",
            "TfL's status named a strike, and it doesn't refund delays caused by strikes.",
        )
    if not disruptions:
        if status_not_recorded:
            return outlook("unclear", "We have no record of what TfL said for part of your trip.")
        return outlook(
            "unclear",
            "TfL's status showed no problem on the line during your trip, so it gave no "
            "reason to go on. TfL checks its own records when you claim.",
        )
    # A stretch with no record could hold any cause, so it never lets a reading stand.
    if status_not_recorded:
        return outlook(
            "unclear",
            "We have no record of what TfL said for part of your trip, so we can't read its "
            "reasons.",
        )
    controls = {_control(s) for s in disruptions}

    def named(*kinds: Control) -> list[str]:
        """The causes TfL named, of these kinds, in trip order: never "No cause given"."""
        return [
            s.cause
            for s in disruptions
            if _control(s) in kinds and s.cause is not None and s.cause != NO_CAUSE
        ]

    if controls == {"tfl"}:
        return outlook(
            "likely",
            f"TfL gave {_named(named('tfl'))} as the reason. That is TfL's own equipment, "
            "trains or staff, which usually counts as within its control.",
        )
    if controls == {"planned"}:
        return outlook("unlikely", "TfL had planned changes to the service, which don't qualify.")
    if controls <= {"outside", "planned"}:
        return outlook(
            "unlikely",
            f"TfL gave {_named(named('outside'))} as the reason, which TfL usually treats as "
            "outside its control.",
        )
    # Hard to say from here: say what TfL named, then what else the trip held.
    tfl, outside, unclear = named("tfl"), named("outside"), named("unclear")
    if unclear:
        first = (
            f"TfL gave {_named(named('tfl', 'outside', 'unclear'))} as the reason, which "
            "doesn't say for certain whether it was within TfL's control."
        )
    elif tfl and outside:
        first = (
            f"TfL gave more than one reason: {_named(named('tfl', 'outside'))}. Some count as "
            "within its control and some don't."
        )
    elif tfl:
        first = f"TfL gave {_named(tfl)} as the reason, which usually counts as within its control."
    elif outside:
        first = (
            f"TfL gave {_named(outside)} as the reason, which TfL usually treats as outside its "
            "control."
        )
    else:
        first = "TfL reported a problem but didn't say what caused it."
    sentences = [first]
    unnamed = any(
        _control(s) == "unclear" and (s.cause or NO_CAUSE) == NO_CAUSE for s in disruptions
    )
    if unnamed and (tfl or outside or unclear):
        sentences.append("For part of your trip it gave no reason.")
    if "planned" in controls:
        sentences.append("Part of the service also had planned changes, which don't qualify.")
    return outlook("unclear", " ".join(sentences))
