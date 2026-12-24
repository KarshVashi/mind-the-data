"""Write docs/data-quality/disruption-causes.md from the saved labels and the seed.

    make review-report

Reads review/labels/disruption_causes.csv and the cause seed only, never the
database, so CI can check the report is up to date. The same two files give
the same bytes. The method is D80: precision per group of the frozen sample,
from pass-1 answers to sampled texts, and no overall figure.
"""

import argparse
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from mtd_review import rule
from mtd_review.labels import LABELS, Decision, Label, read
from mtd_review.sample import PER_GROUP

REPORT = rule.REPO_ROOT / "docs" / "data-quality" / "disruption-causes.md"
# Below this many answers, a group read only in part shows no percentage (D80).
MIN_ANSWERS = 10


@dataclass
class Text:
    """One status text with its sample membership and its answers."""

    reason_text: str
    sample_cause: str | None
    sample_of: int | None
    decisions: list[Decision] = field(default_factory=list)


@dataclass(frozen=True)
class GroupResult:
    """One group of the frozen sample, as table 1 shows it."""

    cause: str
    texts: int
    read: int
    agreed: int

    @property
    def read_in_full(self) -> bool:
        return self.texts <= PER_GROUP and self.read == self.texts

    @property
    def precision(self) -> str:
        if self.read == 0:
            return "not read"
        counts = f"{self.agreed} of {self.read}"
        if not self.read_in_full and self.read < MIN_ANSWERS:
            return f"too few ({counts})"
        return f"{counts} ({percent(self.agreed, self.read)})"


@dataclass(frozen=True)
class Miss:
    reason_text: str
    rule_now: str


@dataclass(frozen=True)
class CurrentResult:
    cause: str
    answered: int
    right: int
    misses: tuple[Miss, ...]


@dataclass(frozen=True)
class SecondPass:
    compared: int
    matched: int


def percent(part: int, whole: int) -> str:
    """A whole percentage, halves rounded up, without floating point."""
    return f"{(200 * part + whole) // (2 * whole)}%"


def collect(labels: Iterable[Label]) -> list[Text]:
    texts: dict[str, Text] = {}
    for label in labels:
        text = texts.setdefault(
            label.reason_text, Text(label.reason_text, label.sample_cause, label.sample_of)
        )
        if (text.sample_cause, text.sample_of) != (label.sample_cause, label.sample_of):
            raise ValueError(f"rows for one text disagree on its sample: {label.reason_text!r}")
        if label.decision is not None:
            text.decisions.append(label.decision)
    return [texts[key] for key in sorted(texts)]


def current(decisions: Sequence[Decision], pass_: int) -> Decision | None:
    """The answer in this pass that no other answer replaces."""
    in_pass = [d for d in decisions if d.pass_ == pass_]
    replaced = {d.supersedes for d in in_pass}
    standing = [d for d in in_pass if d.decision_id not in replaced]
    if len(standing) > 1 or (in_pass and not standing):
        raise ValueError(f"{len(standing)} standing answers in pass {pass_} for one text")
    return standing[0] if standing else None


def first(decisions: Sequence[Decision], pass_: int) -> Decision | None:
    """The first answer in this pass, before any replacement."""
    firsts = [d for d in decisions if d.pass_ == pass_ and d.supersedes is None]
    if len(firsts) > 1:
        raise ValueError(f"{len(firsts)} first answers in pass {pass_} for one text")
    return firsts[0] if firsts else None


def measured(texts: Iterable[Text]) -> list[GroupResult]:
    """Table 1: each sampled group against the current pass-1 answers to its texts."""
    groups: dict[str, tuple[int, int, int]] = {}
    for text in texts:
        if text.sample_cause is None or text.sample_of is None:
            continue
        size, read_, agreed = groups.get(text.sample_cause, (text.sample_of, 0, 0))
        answer = current(text.decisions, 1)
        if answer is not None:
            read_ += 1
            agreed += answer.cause == text.sample_cause
        groups[text.sample_cause] = (size, read_, agreed)
    return [GroupResult(cause, *groups[cause]) for cause in sorted(groups)]


def current_rules(texts: Iterable[Text], patterns: list[rule.Pattern]) -> list[CurrentResult]:
    """Table 2: every answered text, sampled or not, against the rules in this checkout."""
    by_cause: dict[str, list[tuple[str, str]]] = {}
    for text in texts:
        answer = current(text.decisions, 1)
        if answer is not None:
            now = rule.named_cause(text.reason_text, patterns)
            by_cause.setdefault(answer.cause, []).append((text.reason_text, now))
    results = []
    for cause in sorted(by_cause):
        pairs = by_cause[cause]
        misses = tuple(Miss(text, now) for text, now in pairs if now != cause)
        results.append(CurrentResult(cause, len(pairs), len(pairs) - len(misses), misses))
    return results


def second_pass(texts: Iterable[Text]) -> SecondPass:
    """Pass-2 answers to sampled texts against the first pass-1 answer, before any replacement."""
    compared = matched = 0
    for text in texts:
        if text.sample_cause is None:
            continue
        again = current(text.decisions, 2)
        before = first(text.decisions, 1)
        if again is not None and before is not None:
            compared += 1
            matched += again.cause == before.cause
    return SecondPass(compared, matched)


_MARKDOWN = re.compile(r"([\\`*_\[\]<>|#])")


def escape(text: str) -> str:
    return _MARKDOWN.sub(r"\\\1", text)


def render(labels: Sequence[Label], seed: Path = rule.SEED) -> str:
    texts = collect(labels)
    patterns = rule.read_patterns(seed)
    groups = measured(texts)
    rules_now = current_rules(texts, patterns)
    again = second_pass(texts)
    out = [
        "# Disruption causes: how often the rules name the right cause",
        "",
        (
            "Built by `make review-report` from `review/labels/disruption_causes.csv` and"
            " `transform/seeds/disruption_cause_patterns.csv`. Do not edit by hand; a unit"
            " test fails when this file is out of date. The method is D80 in"
            " `docs/DECISIONS.md`: the question is which cause a text names first."
        ),
        "",
        (
            f"Rules in this checkout: `{rule.judge(seed)}`. The rules the sample was drawn"
            " with are recorded in D80."
        ),
        "",
    ]
    if not any(text.decisions for text in texts):
        out += ["No texts have been labelled yet.", ""]
    out += [
        "## Measured accuracy",
        "",
        (
            "One row per group of the frozen sample: the texts the rules named with that"
            " cause when the sample was drawn. Agreed means the reader's current pass-1"
            " answer is the same cause. This describes the rules as they were when the"
            " sample was drawn, so it does not change when a pattern does. Only sampled"
            " texts count; answers to texts outside the sample never do. There is no"
            " overall figure, because groups are sampled at different rates. A group"
            f" read only in part with fewer than {MIN_ANSWERS} answers shows too few."
        ),
        "",
    ]
    if groups:
        out += [
            "| Rules' cause | Texts in group | Texts read | Texts agreed | Precision |",
            "| --- | --- | --- | --- | --- |",
        ]
        for group in groups:
            precision = group.precision + ("; read in full" if group.read_in_full else "")
            out.append(
                f"| {escape(group.cause)} | {group.texts} | {group.read} | {group.agreed}"
                f" | {precision} |"
            )
    else:
        out.append("No sample has been drawn yet.")
    out += [
        "",
        "## Current rules on the same texts",
        "",
        (
            "One row per cause the reader chose, over every answered text, sampled or not:"
            " how many the rules in this checkout now name the same way. It shows whether a"
            " pattern change made anything worse. It is not a fresh accuracy figure: the"
            " texts were not drawn for these rules, and the gaps list favours texts the"
            " rules could not name."
        ),
        "",
    ]
    if rules_now:
        out += [
            "| Reader's cause | Texts answered | Rules now agree |",
            "| --- | --- | --- |",
        ]
        out += [f"| {escape(r.cause)} | {r.answered} | {r.right} |" for r in rules_now]
        missed = [r for r in rules_now if r.misses]
        if missed:
            out += ["", "### Misses", ""]
            for result in missed:
                out += [f"{escape(result.cause)}:", ""]
                out += [
                    f"- {escape(miss.reason_text)} (rules now: {escape(miss.rule_now)})"
                    for miss in result.misses
                ]
                out.append("")
            out.pop()
    else:
        out.append("No answers yet.")
    if again.compared:
        out += [
            "",
            "## Second pass",
            "",
            (
                "Pass-2 answers to sampled texts (D80 asks for them at least 3 days after"
                " the first pass, without the earlier answers on show) against the first"
                f" pass-1 answer to the same text, before any replacement: {again.matched} of {again.compared} match"
                f" ({percent(again.matched, again.compared)})."
            ),
        ]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--labels", type=Path, default=LABELS)
    parser.add_argument("--out", type=Path, default=REPORT)
    args = parser.parse_args(argv)
    args.out.write_text(render(read(args.labels)), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
