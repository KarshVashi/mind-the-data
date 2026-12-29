"""The cause TfL named (D74, as int_status_causes) and the refund outlook read from it."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from mtd_late import seeds
from mtd_late.causes import (
    CONTROL,
    NO_CAUSE,
    OVERRUN_PATTERNS,
    Disruption,
    cause_of,
    compile_patterns,
    fold,
    names_a_strike,
    names_an_overrun,
    refund_outlook,
)
from mtd_late.lines import CANDIDATE_LINES, CHECKER_LINES, LEFT_OUT, REFUND_MINUTES

from .helpers import OWED

UNIT_TESTS = (
    Path(__file__).resolve().parents[2]
    / "transform"
    / "models"
    / "intermediate"
    / "_unit_tests_causes.yml"
)
SAMPLE_PHRASES = (
    Path(__file__).resolve().parents[2]
    / "transform"
    / "tests"
    / "assert_disruption_cause_patterns_match_sample_phrases.sql"
)
PATTERNS = compile_patterns(seeds.cause_patterns())


def dbt_case() -> tuple[list[dict[str, str]], list[tuple[str | None, str]]]:
    """The first dbt unit test of int_status_causes: its patterns, and each reason with its cause."""
    test: dict[str, Any] = yaml.safe_load(UNIT_TESTS.read_text())["unit_tests"][0]
    given = {g["input"]: g["rows"] for g in test["given"]}
    patterns = [
        {k: str(v) for k, v in row.items()} for row in given["ref('disruption_cause_patterns')"]
    ]
    reasons = {
        row["line_minute_key"]: row["reason"] for row in given["ref('int_line_minute_status')"]
    }
    expected = [(reasons[row["line_minute_key"]], row["cause"]) for row in test["expect"]["rows"]]
    return patterns, expected


def test_the_cause_matches_dbts_unit_test_case_by_case() -> None:
    rows, expected = dbt_case()
    patterns = compile_patterns(rows)
    assert expected, "the dbt unit test has rows"
    for reason, cause in expected:
        assert cause_of(reason, patterns) == cause, reason


def test_the_real_patterns_name_dbts_sample_phrases() -> None:
    # The dbt singular test's phrases, against the full seed: pins the match that
    # int_status_causes gets in Athena, not just the unit test's subset.
    found = re.findall(r"\(\s*'([^']*)',\s*(?:'([^']*)'|null)\s*\)", SAMPLE_PHRASES.read_text())
    assert len(found) == 23
    for reason, cause in found:
        assert cause_of(reason, PATTERNS) == (cause or NO_CAUSE), reason


def test_overruns_are_read_as_d69_reads_them() -> None:
    rows = seeds._rows("planned_works_reasons.csv", seeds.SEEDS)
    assert tuple(r["pattern"] for r in rows if r["signal"] == "overrun") == OVERRUN_PATTERNS
    assert names_an_overrun("Part closure while planned engineering works overrun.")
    assert names_an_overrun("Engineering works are taking longer than expected.")
    assert not names_an_overrun("No service due to planned engineering works.")


def test_folding_matches_int_status_causes() -> None:
    assert fold("VICTORIA  LINE:\tSEVERE|DELAYS ") == " victoria line: severe delays "
    assert fold(None) == "  "


def test_the_earliest_named_cause_wins_with_the_real_patterns() -> None:
    reason = "Central Line: No service while emergency services deal with a fire near the track."
    assert cause_of(reason, PATTERNS) == "Emergency services and security alerts"
    assert cause_of("Minor delays.", PATTERNS) == NO_CAUSE


def test_every_seeded_cause_has_a_reading() -> None:
    assert {p.cause for p in PATTERNS} | {NO_CAUSE} == set(CONTROL)


@pytest.mark.parametrize(
    ("reason", "strike"),
    [
        ("No service due to strike action.", True),
        ("Reduced service because of industrial action by the RMT.", True),
        ("Severe delays due to a points failure at Stratford.", False),
        ("Minor delays after a lightning strike damaged signalling.", False),
        ("Severe delays due to a bridge strike at Stratford.", False),
        ("No service due to strikes.", True),
        ("Severe delays due to a strike by RMT members.", True),
        ("Minor delays after lightning strikes damaged signalling.", False),
        ("Severe delays after two bridge strikes at Stratford.", False),
        ("Strike action has been called off. Good service.", False),
        ("The strike has now been suspended.", False),
    ],
)
def test_strikes_are_spotted_in_the_reason(reason: str, strike: bool) -> None:
    assert names_a_strike(reason) is strike


def said(
    cause: str | None,
    reason: str = "Delays.",
    status: str = "Severe Delays",
    *,
    planned: bool = False,
) -> Disruption:
    return Disruption(status, reason, cause, planned)


def outlook(
    late: int = 25,
    minutes: int | None = 15,
    *runs: Disruption,
    strike: bool = False,
    missing: bool = False,
) -> tuple[str, str]:
    result = refund_outlook(
        late_minutes=late,
        refund_minutes=minutes,
        line_name="Central line",
        strike_day=strike,
        said=list(runs),
        status_not_recorded=missing,
    )
    return result.outlook, result.because


def test_tfls_own_fault_is_likely() -> None:
    kind, because = outlook(25, 15, said("Signal failures"), said("Signal failures"))
    assert kind == "likely"
    assert because.startswith("TfL gave signal failures as the reason.")


def test_someone_elses_fault_is_unlikely() -> None:
    assert outlook(25, 15, said("People, animals or objects on the track"))[0] == "unlikely"


def test_a_mix_is_hard_to_say() -> None:
    kind, because = outlook(25, 15, said("Signal failures"), said("Customer incidents and illness"))
    assert kind == "unclear"
    assert "signal failures and customer incidents and illness" in because


def test_planned_changes_are_unlikely() -> None:
    assert outlook(25, 15, said("Engineering works and overruns", planned=True))[0] == "unlikely"


def test_an_unplanned_engineering_overrun_counts_as_tfls() -> None:
    assert outlook(25, 15, said("Engineering works and overruns"))[0] == "likely"


def test_an_overrun_tfl_filed_as_planned_counts_as_tfls() -> None:
    overran = said(
        "Engineering works and overruns",
        "Part closure while planned engineering works overrun.",
        planned=True,
    )
    assert outlook(25, 15, overran)[0] == "likely"


def test_a_strike_beats_any_cause() -> None:
    assert outlook(25, 15, said("Signal failures"), strike=True)[0] == "unlikely"
    strike_text = said(NO_CAUSE, "Part suspended due to strike action.")
    assert outlook(25, 15, said("Signal failures"), strike_text)[0] == "unlikely"


def test_a_strike_day_says_so_whatever_the_lines_rule() -> None:
    for minutes in (30, None):
        kind, because = outlook(20, minutes, said("Signal failures"), strike=True)
        assert kind == "unlikely"
        assert because.startswith("A strike was called for this day")


def test_below_the_lines_threshold_is_unlikely_whatever_the_cause() -> None:
    kind, because = outlook(20, 30, said("Signal failures"))
    assert kind == "unlikely"
    assert "30 minutes or more" in because


def test_no_rule_known_is_hard_to_say() -> None:
    assert outlook(40, None, said("Signal failures"))[0] == "unclear"


def test_good_service_only_or_no_cause_is_hard_to_say() -> None:
    assert outlook(25, 15, said(None, "", "Good Service"))[0] == "unclear"
    assert outlook(25, 15)[1].startswith("TfL's status showed no problem")
    assert outlook(25, 15, missing=True)[1].startswith("We have no record")
    assert outlook(25, 15, said(NO_CAUSE))[1] == (
        "TfL reported a problem but didn't say what caused it."
    )
    assert "doesn't say for certain whether" in outlook(25, 15, said("Train cancellations"))[1]


def test_every_line_is_covered_considered_or_left_out_with_a_reason() -> None:
    known = {row["line_id"] for row in seeds._rows("lines.csv", seeds.SEEDS)}
    named = set(CHECKER_LINES) | set(CANDIDATE_LINES) | set(LEFT_OUT)
    assert named == known
    assert not set(CHECKER_LINES) & (set(CANDIDATE_LINES) | set(LEFT_OUT))
    modes = {row["mode_name"] for row in seeds._rows("lines.csv", seeds.SEEDS)}
    assert modes - set(REFUND_MINUTES) == {"tram"}


def test_a_named_cause_whose_side_is_unclear_stops_a_likely() -> None:
    kind, because = outlook(25, 15, said("Signal failures"), said("Late running"))
    assert kind == "unclear"
    assert "signal failures and late running" in because


def test_a_named_cause_whose_side_is_unclear_stops_an_unlikely() -> None:
    kind, _ = outlook(25, 15, said("Customer incidents and illness"), said("Train cancellations"))
    assert kind == "unclear"


def test_part_of_the_status_unrecorded_stops_any_reading() -> None:
    kind, because = outlook(25, 15, said("Signal failures"), missing=True)
    assert kind == "unclear"
    assert because.startswith("We have no record")


def test_a_stretch_without_a_cause_is_said_apart_from_the_named_ones() -> None:
    kind, because = outlook(25, 15, said("Signal failures"), said(NO_CAUSE))
    assert kind == "unclear"
    assert because == (
        "TfL gave signal failures as the reason, which usually counts as within its control."
        " For part of your trip it gave no reason."
    )


def test_tfls_own_fault_beside_planned_changes_is_hard_to_say() -> None:
    kind, because = outlook(
        25, 15, said("Signal failures"), said("Planned service changes", planned=True)
    )
    assert kind == "unclear"
    assert because == (
        "TfL gave signal failures as the reason, which usually counts as within its control."
        " Part of the service also had planned changes, which don't qualify."
    )


def test_three_causes_are_listed_with_semicolons() -> None:
    _, because = outlook(
        25,
        15,
        said("Signal failures"),
        said("People, animals or objects on the track"),
        said("Train cancellations"),
    )
    assert (
        "signal failures; people, animals or objects on the track; and train cancellations"
        in because
    )


def test_no_outlook_says_a_refund_is_owed_or_quotes_no_cause_given() -> None:
    runs = [
        (),
        (said("Signal failures"),),
        (said("Customer incidents and illness"),),
        (said("Signal failures"), said("Customer incidents and illness")),
        (said("Engineering works and overruns", planned=True),),
        (said(NO_CAUSE),),
        (said("Train cancellations"),),
        (said("Signal failures"), said(NO_CAUSE)),
        (said("Customer incidents and illness"), said(NO_CAUSE)),
        (
            said("Train cancellations"),
            said(NO_CAUSE),
            said("Planned service changes", planned=True),
        ),
        (said(NO_CAUSE), said("Planned service changes", planned=True)),
        (said("Signal failures"), said("Planned service changes", planned=True)),
    ]
    for late, minutes in ((25, 15), (20, 30), (40, None)):
        for run in runs:
            for strike in (False, True):
                for missing in (False, True):
                    _, because = outlook(late, minutes, *run, strike=strike, missing=missing)
                    assert not OWED.search(because), because
                    assert NO_CAUSE.lower() not in because.lower(), because
