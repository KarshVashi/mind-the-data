"""The disruption-cause rule (D74) in Python: the one copy outside the SQL.

int_status_causes applies the patterns in seed disruption_cause_patterns:
of the causes whose pattern matches the normalised text, the one whose match
starts first wins, and equal starts go to the lower priority number. A text
matching none, or a missing one, is "No cause given". The unit tests of the
seed and the review desk both use this module, so they cannot drift apart.
"""

import csv
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED = REPO_ROOT / "transform" / "seeds" / "disruption_cause_patterns.csv"
NO_CAUSE = "No cause given"
# A cause the reader can name that no pattern gives. It always needs a note.
OTHER_CAUSE = "Other named cause"
# Causes an answer may name that are not in the seed.
EXTRA_CAUSES = (NO_CAUSE, OTHER_CAUSE)


@dataclass(frozen=True)
class Pattern:
    cause: str
    pattern: str
    priority: int


def read_patterns(seed: Path = SEED) -> list[Pattern]:
    with seed.open(newline="", encoding="utf-8") as handle:
        return [
            Pattern(cause=row["cause"], pattern=row["pattern"], priority=int(row["priority"]))
            for row in csv.DictReader(handle)
        ]


def judge(seed: Path = SEED) -> str:
    """The rules' version: any edit to the seed file makes a new judge."""
    return "rule@" + hashlib.sha256(seed.read_bytes()).hexdigest()[:12]


# ASCII whitespace, as Java's \s is. Python's own \s and strip() would also
# fold a no-break space, which the SQL may keep; the loader refuses a text
# that this does not leave as it is.
_WHITESPACE = " \t\n\x0b\f\r"
_RUNS = re.compile(f"[{_WHITESPACE}]+")


def normalise(reason: str | None) -> str:
    """The text as int_status_causes normalises it, without the space it adds at each end."""
    return _RUNS.sub(" ", (reason or "").replace("|", " ")).strip(_WHITESPACE).lower()


def named_cause(reason: str | None, patterns: list[Pattern] | None = None) -> str:
    """The cause the rule gives a status text."""
    # A space at each end, as in the model, so every leading boundary has a
    # character to consume and match starts are comparable.
    text = " " + normalise(reason) + " "
    best: tuple[int, int, str] | None = None
    for row in read_patterns() if patterns is None else patterns:
        found = re.search(row.pattern, text)
        if found:
            candidate = (found.start(), row.priority, row.cause)
            if best is None or candidate < best:
                best = candidate
    return best[2] if best else NO_CAUSE
