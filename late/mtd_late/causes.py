"""The cause TfL named, and what it suggests about a refund.

The cause follows D74 exactly (int_status_causes): of the patterns in seed
disruption_cause_patterns that match the folded, lower-cased reason, the one
whose match starts first wins, and the priority number breaks a tie. The load
works it out once per status run and stores it, so the web image needs no
seed files.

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

NO_CAUSE = "No cause given"
# Trino's \s (Joni): the folding must match int_status_causes character for character.
_SPACES = re.compile(r"[ \t\n\x0b\f\r]+")
# TfL never refunds delays caused by strikes, and the D74 patterns have no strike cause.
# TfL's wordings: "strike action", "industrial action", "due to strikes". A bare
# "strike" is left out: "a lightning strike" and "a bridge strike" are not strikes.
_STRIKE = re.compile(r"(^|[^a-z])(strike action|industrial action|strikes)([^a-z]|$)")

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
    return _STRIKE.search(fold(reason)) is not None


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
    if said.is_planned:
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

    if refund_minutes is None:
        return outlook("unclear", f"We don't know TfL's refund rule for the {line_name}.")
    if late_minutes < refund_minutes:
        return outlook(
            "unlikely",
            f"On the {line_name}, TfL refunds only delays of {refund_minutes} minutes or more.",
        )
    disruptions = [s for s in said if _is_disruption(s)]
    if strike_day:
        return outlook(
            "unlikely",
            "A strike was called for this day, and TfL doesn't refund delays caused by strikes.",
        )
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
    causes = [s.cause or NO_CAUSE for s in disruptions]
    if controls == {"tfl"}:
        return outlook(
            "likely",
            f"TfL gave {_named(causes)} as the reason. That is TfL's own equipment, trains or "
            "staff, which usually counts as within its control.",
        )
    if controls == {"planned"}:
        return outlook("unlikely", "TfL had planned changes to the service, which don't qualify.")
    if controls <= {"outside", "planned"}:
        named = [s.cause or NO_CAUSE for s in disruptions if _control(s) == "outside"]
        return outlook(
            "unlikely",
            f"TfL gave {_named(named)} as the reason, which TfL usually treats as outside "
            "its control.",
        )
    if set(causes) == {NO_CAUSE}:
        return outlook("unclear", "TfL reported a problem but didn't say what caused it.")
    if "tfl" in controls and "outside" in controls:
        return outlook(
            "unclear",
            f"TfL gave more than one reason: {_named(causes)}. Some count as within its "
            "control and some don't.",
        )
    return outlook(
        "unclear",
        f"TfL gave {_named(causes)} as the reason, which doesn't say for certain whether it "
        "was within TfL's control.",
    )
