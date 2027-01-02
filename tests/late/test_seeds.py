"""The dbt seeds the loader shares: service hours and the strike days left out of "usual"."""

from datetime import date
from pathlib import Path

from mtd_late import seeds

from .helpers import HOURS

LINES = "line_id,line_name,mode_name,colour,is_low_volume\ncentral,Central,tube,#DA291C,false\n"
HEADER = (
    "action_id,union_name,applies_to,applies_to_id,start_london_date,end_london_date,status,"
    "description,source_publisher,source_title,source_date,source_url\n"
)


def write_seeds(tmp_path: Path, actions: list[str]) -> Path:
    (tmp_path / "lines.csv").write_text(LINES)
    (tmp_path / "seed_industrial_action.csv").write_text(
        HEADER + "".join(a + "\n" for a in actions)
    )
    return tmp_path


def action(applies_to: str, applies_id: str, start: str, end: str, status: str) -> str:
    return f"x-{start}-{status},U,{applies_to},{applies_id},{start},{end},{status},d,p,t,{start},u"


def test_strike_statuses_that_keep_a_day_out(tmp_path: Path) -> None:
    folder = write_seeds(
        tmp_path,
        [
            action("mode", "tube", "2026-11-26", "2026-11-27", "held"),
            action("mode", "tube", "2026-12-17", "2026-12-18", "called_off"),
            action("mode", "tube", "2027-02-17", "2027-02-17", "announced"),
            action("mode", "tube", "2026-12-01", "2026-12-01", "outcome_unknown"),
            action("line", "central", "2026-12-03", "2026-12-03", "held"),
            action("line", "victoria", "2026-12-04", "2026-12-04", "held"),
            action("mode", "dlr", "2026-12-05", "2026-12-05", "held"),
            action("line", "central", "2026-12-06", "2026-12-06", "held_no_service_impact"),
        ],
    )
    assert seeds.strike_days("central", folder) == {
        date(2026, 11, 26),
        date(2026, 11, 27),
        date(2027, 2, 17),
        date(2026, 12, 1),
        date(2026, 12, 3),
    }


def test_the_real_seeds_hold_the_central_line_hours_the_tests_use() -> None:
    assert seeds.service_hours("central") == HOURS


def test_the_real_seeds_mark_the_november_strike() -> None:
    days = seeds.strike_days("central")
    assert {date(2026, 11, 26), date(2026, 11, 27)} <= days
    assert date(2026, 12, 17) not in days  # called off
