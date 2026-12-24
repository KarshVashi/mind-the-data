"""Draw the D80 sample, once.

    make review-sample

Texts are grouped by the current judge's answer. From each group up to 12
are taken, in the order of md5('d80' || reason_key), so a group of 12 or
fewer is read in full. Each sampled text keeps the rule's answer and its
group's size as drawn. A second draw is refused: the sample is frozen.
"""

import argparse
import sys
from dataclasses import dataclass

import psycopg
from psycopg.rows import TupleRow

from mtd_review import rule

Conn = psycopg.Connection[TupleRow]
PER_GROUP = 12
SALT = "d80"


class SampleRefused(RuntimeError):
    """The sample exists already, or there is nothing to draw it from."""


@dataclass(frozen=True)
class Group:
    cause: str
    texts: int
    sampled: int


DRAW = """
with judged as (
    select
        r.reason_key,
        p.cause,
        count(*) over (partition by p.cause) as group_size,
        row_number() over (
            partition by p.cause
            order by md5(%(salt)s || r.reason_key) collate "C"
        ) as pick
    from reason as r
    inner join prediction as p
        on p.reason_key = r.reason_key and p.judge = %(judge)s
)
update reason
set sample_cause = judged.cause, sample_of = judged.group_size
from judged
where judged.reason_key = reason.reason_key and judged.pick <= %(per_group)s
returning reason.sample_cause, reason.sample_of
"""


def draw(conn: Conn, judge: str) -> list[Group]:
    """Draw and freeze the sample with this judge's answers. Needs an autocommit connection."""
    if not conn.autocommit:
        raise ValueError("draw needs an autocommit connection")
    with conn.transaction():
        # Two draws started at once: the second waits here, then sees the first.
        conn.execute("lock table reason in exclusive mode")
        if conn.execute("select 1 from reason where sample_cause is not null limit 1").fetchone():
            raise SampleRefused("the sample is drawn already; it is drawn once (D80)")
        row = conn.execute(
            "select count(*), count(*) filter (where p.reason_key is null)"
            " from reason as r left join prediction as p"
            " on p.reason_key = r.reason_key and p.judge = %s",
            (judge,),
        ).fetchone()
        assert row is not None
        texts, unjudged = row
        if texts == 0:
            raise SampleRefused("no texts loaded: run make review-load first")
        if unjudged:
            raise SampleRefused(
                f"{unjudged} texts have no answer from {judge}: run make review-load"
            )
        drawn = conn.execute(DRAW, {"salt": SALT, "judge": judge, "per_group": PER_GROUP})
        sizes: dict[str, tuple[int, int]] = {}
        for cause, group_size in drawn.fetchall():
            sizes[cause] = (group_size, sizes.get(cause, (0, 0))[1] + 1)
    return [Group(cause, total, sampled) for cause, (total, sampled) in sorted(sizes.items())]


def main(argv: list[str] | None = None) -> int:
    from mtd_review.local import open_home

    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.parse_args(argv)
    judge = rule.judge()
    with open_home() as conn:
        try:
            groups = draw(conn, judge)
        except SampleRefused as refused:
            print(f"review-sample: {refused}", file=sys.stderr)
            return 1
    for group in groups:
        print(f"{group.sampled:>4} of {group.texts:>5}  {group.cause}")
    print(f"{sum(g.sampled for g in groups)} texts sampled with {judge}; record it in D80.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
