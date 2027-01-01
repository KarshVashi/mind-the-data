"""The dbt seeds the late-trip checker shares with the warehouse.

The loader runs in a checkout of the repository, so it reads the same seed
files dbt does rather than a copy that could drift.
"""

import csv
from datetime import date, timedelta
from pathlib import Path

SEEDS = Path(__file__).resolve().parents[2] / "transform" / "seeds"
# A strike row with one of these statuses keeps its days out of "usual"
# (D81): the strikes-excluded league's rule (D60) plus outcome_unknown.
EXCLUDED_STRIKE_STATUSES = frozenset({"held", "announced", "outcome_unknown"})


def _rows(name: str, seeds: Path) -> list[dict[str, str]]:
    with (seeds / name).open(newline="") as handle:
        return list(csv.DictReader(handle))


def line_row(line_id: str, seeds: Path = SEEDS) -> dict[str, str]:
    for row in _rows("lines.csv", seeds):
        if row["line_id"] == line_id:
            return row
    raise KeyError(f"{line_id} is not in lines.csv")


def line_mode(line_id: str, seeds: Path = SEEDS) -> str:
    return line_row(line_id, seeds)["mode_name"]


def cause_patterns(seeds: Path = SEEDS) -> list[dict[str, str]]:
    """D74's rows (cause, pattern, priority), as int_status_causes reads them."""
    return _rows("disruption_cause_patterns.csv", seeds)


def service_hours(line_id: str, seeds: Path = SEEDS) -> dict[str, tuple[int, int]]:
    """Scheduled minutes from London midnight per day type (line_operating_hours.csv)."""
    hours = {
        row["day_type"]: (int(row["service_start_minute"]), int(row["service_end_minute"]))
        for row in _rows("line_operating_hours.csv", seeds)
        if row["line_id"] == line_id
    }
    if not hours:
        raise KeyError(f"{line_id} has no rows in line_operating_hours.csv")
    return hours


def strike_days(line_id: str, seeds: Path = SEEDS) -> frozenset[date]:
    """London dates of strikes that apply to the line, as rpt_league_strikes_excluded expands them."""
    mode = line_mode(line_id, seeds)
    days: set[date] = set()
    for row in _rows("seed_industrial_action.csv", seeds):
        applies = (row["applies_to"] == "mode" and row["applies_to_id"] == mode) or (
            row["applies_to"] == "line" and row["applies_to_id"] == line_id
        )
        if not applies or row["status"] not in EXCLUDED_STRIKE_STATUSES:
            continue
        day = date.fromisoformat(row["start_london_date"])
        last = date.fromisoformat(row["end_london_date"])
        while day <= last:
            days.add(day)
            day += timedelta(days=1)
    return frozenset(days)
