"""The judge's name and the text normalisation the review desk relies on."""

import re
import shutil
from pathlib import Path

from mtd_review import rule


def test_judge_is_rule_and_12_hex_digits_of_the_seed() -> None:
    assert re.fullmatch(r"rule@[0-9a-f]{12}", rule.judge())


def test_any_edit_to_the_seed_is_a_new_judge(tmp_path: Path) -> None:
    copy = tmp_path / "disruption_cause_patterns.csv"
    shutil.copy(rule.SEED, copy)
    assert rule.judge(copy) == rule.judge()
    copy.write_text(copy.read_text().replace("signal(l?ing)?", "signal(ling)?"))
    assert rule.judge(copy) != rule.judge()


def test_normalise_is_what_the_rule_sees() -> None:
    raw = "  Victoria  LINE: Severe delays | due to a POINTS\tfailure.  "
    assert rule.normalise(raw) == "victoria line: severe delays due to a points failure."
    assert rule.normalise(rule.normalise(raw)) == rule.normalise(raw)
    assert rule.named_cause(rule.normalise(raw)) == rule.named_cause(raw) == "Points failures"
    assert rule.normalise(None) == ""


def test_normalise_folds_ascii_whitespace_only() -> None:
    # As the SQL's \s: a no-break space is left for the rule to see.
    assert rule.normalise(" a\t\x0b\f\r\nb\xa0c ") == "a b\xa0c"


def test_the_extra_causes_are_not_in_the_seed() -> None:
    assert not {p.cause for p in rule.read_patterns()} & set(rule.EXTRA_CAUSES)
