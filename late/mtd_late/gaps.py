"""Collection gaps: stretches with no successful arrivals poll for a line (D81).

Two successful polls more than 150 seconds apart leave a gap between them,
the rule the station views use (`collection_gap_seconds` in dbt). A trip
whose window overlaps a gap is `not_known`, never on time or late.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise

COLLECTION_GAP = timedelta(seconds=150)
# Polls this far either side of a day are read, so a gap that starts before
# the day, or runs past it, is still seen at the day's edge.
READ_MARGIN = timedelta(minutes=10)


@dataclass(frozen=True)
class Gap:
    starts_at: datetime
    ends_at: datetime


def collection_gaps(
    polled_at: Iterable[datetime],
    start: datetime,
    end: datetime,
    *,
    max_gap: timedelta = COLLECTION_GAP,
    margin: timedelta = READ_MARGIN,
) -> list[Gap]:
    """The gaps inside [start, end), from the successful polls of [start - margin, end + margin).

    The ends of the read window stand in for polls, so a window with no poll
    near one end has a gap from (or to) that end of the day.
    """
    points = sorted({p for p in polled_at if start - margin <= p < end + margin})
    edges = [start - margin, *points, end + margin]
    gaps: list[Gap] = []
    for before, after in pairwise(edges):
        if after - before <= max_gap:
            continue
        clipped = Gap(max(before, start), min(after, end))
        if clipped.starts_at < clipped.ends_at:
            gaps.append(clipped)
    return gaps
