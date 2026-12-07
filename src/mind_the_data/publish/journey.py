"""journey/{iso_week}.json: measured run times and countdown drift per line.

One file per week holds what a journey planner needs for every line: the run
time between adjacent stations per direction and time band (D72), and how far
TfL's countdown drifts at 2, 5 and 10 minutes out (D71). It is keyed by line,
direction and station pair, like a timetable, so a planner can lay it over its
own route graph without fetching a file per station.

Missing data is never good service. Every line is listed; a line, segment,
band or horizon that is not measured says so with a reason, and its times are
null, never zero. A segment absent from a line's list was never run on that
line by a followed train, which the line's own status does not cover: read it
as not measured (`no_runs`).
"""

import csv
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from mind_the_data.publish.documents import Stamp, _round, dbt_vars, envelope, iso_week_of
from mind_the_data.publish.league import Window
from mind_the_data.publish.marts import CountdownDriftRow, LineInfo, SegmentBandRow

JOURNEY_PATH_TEMPLATE = "journey/{iso_week}.json"
# The decisions the figures in this file wait on (docs/DECISIONS.md). D71 and
# D72 were settled on 2026-12-02; the field stays for any later change.
JOURNEY_OPEN_DECISIONS: tuple[str, ...] = ()

NOT_FOLLOWED = "vehicle_ids_not_followed"
NO_RUNS_THIS_WEEK = "no_runs_this_week"
NO_ARRIVALS_SCORED = "no_arrivals_scored"
TOO_FEW_RUNS = "too_few_runs"
TOO_FEW_MATCHED = "too_few_matched"
# Data on fewer than 7 London days of the week: the feed started or stopped
# part way, the tables were not rebuilt to the week's end, or the line did not
# run on a day. A part-week figure is never published as the week's.
PARTIAL_WEEK = "partial_week"
DAYS_IN_WEEK = 7


def journey_path(week_start: date) -> str:
    return JOURNEY_PATH_TEMPLATE.format(iso_week=iso_week_of(week_start))


@dataclass(frozen=True)
class TimeBand:
    day_class: str
    time_band: str
    start_minute: int
    end_minute: int


def load_time_bands(seeds_dir: Path) -> list[TimeBand]:
    with (seeds_dir / "time_bands.csv").open(newline="") as f:
        return [
            TimeBand(
                day_class=row["day_class"],
                time_band=row["time_band"],
                start_minute=int(row["band_start_minute"]),
                end_minute=int(row["band_end_minute"]),
            )
            for row in csv.DictReader(f)
        ]


def _clock(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _band(row: SegmentBandRow) -> dict[str, Any]:
    return {
        "time_band": row.time_band,
        "status": row.measured_status,
        "reason": row.measured_withheld_reason,
        "runs": row.runs,
        "p50_seconds": row.p50_seconds,
        "p90_seconds": row.p90_seconds,
        "paired_share": _round(row.paired_share, 4),
    }


def run_times_document(
    line: LineInfo, rows: Sequence[SegmentBandRow], partial_id_lines: Sequence[str] = ()
) -> dict[str, Any]:
    """A line's segments for the week, with the line's own status first."""
    if not line.links_by_vehicle_id:
        status, reason = "not_measured", NOT_FOLLOWED
    elif not rows:
        status, reason = "not_measured", NO_RUNS_THIS_WEEK
    elif any(r.measured_status == "measured" for r in rows):
        status, reason = "measured", None
    elif all(r.measured_status == "withheld" for r in rows):
        status, reason = "withheld", rows[0].measured_withheld_reason
    elif any(r.measured_withheld_reason == PARTIAL_WEEK for r in rows):
        status, reason = "not_measured", PARTIAL_WEEK
    else:
        status, reason = "not_measured", TOO_FEW_RUNS
    segments: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        segments[(row.direction, row.from_naptan_id, row.to_naptan_id)].append(_band(row))
    return {
        "status": status,
        "reason": reason,
        "is_partial_id_line": line.line_id in partial_id_lines
        or any(r.is_partial_id_line for r in rows),
        "segments": [
            {
                "direction": direction,
                "from_naptan_id": from_id,
                "to_naptan_id": to_id,
                "bands": sorted(bands, key=lambda b: str(b["time_band"])),
            }
            for (direction, from_id, to_id), bands in sorted(segments.items())
        ],
    }


def _horizon_reason(row: CountdownDriftRow) -> str | None:
    if row.days_with_arrivals < DAYS_IN_WEEK:
        return PARTIAL_WEEK
    return None if row.is_shown else TOO_FEW_MATCHED


def _horizon(row: CountdownDriftRow) -> dict[str, Any]:
    reason = _horizon_reason(row)
    shown = reason is None
    return {
        "horizon_minutes": row.horizon_minutes,
        "status": "measured" if shown else "not_measured",
        "reason": reason,
        "eligible_arrivals": row.eligible_arrivals,
        "matched_predictions": row.matched_predictions,
        "matched_share": _round(row.matched_share, 4),
        # Too few matches to trust: the figures are left out, never shown small.
        "median_signed_error_seconds": row.median_signed_error_seconds if shown else None,
        "median_abs_error_seconds": row.median_abs_error_seconds if shown else None,
        "p90_abs_error_seconds": row.p90_abs_error_seconds if shown else None,
        "within_60s_share": _round(row.within_60s_share, 4) if shown else None,
        "countdown_minute_seconds": _round(row.countdown_minute_seconds, 2) if shown else None,
    }


def countdown_drift_document(line: LineInfo, rows: Sequence[CountdownDriftRow]) -> dict[str, Any]:
    if not line.links_by_vehicle_id:
        status, reason = "not_measured", NOT_FOLLOWED
    elif not rows:
        status, reason = "not_measured", NO_ARRIVALS_SCORED
    elif any(_horizon_reason(r) is None for r in rows):
        status, reason = "measured", None
    elif any(r.days_with_arrivals < DAYS_IN_WEEK for r in rows):
        status, reason = "not_measured", PARTIAL_WEEK
    else:
        status, reason = "not_measured", TOO_FEW_MATCHED
    return {
        "status": status,
        "reason": reason,
        "horizons": [_horizon(r) for r in sorted(rows, key=lambda r: r.horizon_minutes)],
    }


def journey_weeks(
    candidates: Sequence[date],
    segments: Sequence[SegmentBandRow],
    drift: Sequence[CountdownDriftRow],
) -> list[date]:
    """The candidate weeks (complete league weeks) with any journey row."""
    with_rows = {r.week_start for r in segments} | {r.week_start for r in drift}
    return sorted(w for w in set(candidates) if w in with_rows)


def journey_document(
    week_start: date,
    lines: Sequence[LineInfo],
    segments: Sequence[SegmentBandRow],
    drift: Sequence[CountdownDriftRow],
    stamp: Stamp,
    transform_dir: Path,
) -> dict[str, Any]:
    window = Window.for_iso_week(iso_week_of(week_start))
    by_line_segments: dict[str, list[SegmentBandRow]] = defaultdict(list)
    for row in segments:
        if row.week_start == week_start:
            by_line_segments[row.line_id].append(row)
    by_line_drift: dict[str, list[CountdownDriftRow]] = defaultdict(list)
    for d in drift:
        if d.week_start == week_start:
            by_line_drift[d.line_id].append(d)
    variables = dbt_vars(transform_dir)
    return {
        **envelope(stamp, window, None),
        "iso_week": iso_week_of(week_start),
        "open_decisions": list(JOURNEY_OPEN_DECISIONS),
        "time_bands": [
            {
                "time_band": band.time_band,
                "day_class": band.day_class,
                "start": _clock(band.start_minute),
                "end": _clock(band.end_minute),
            }
            for band in load_time_bands(transform_dir / "seeds")
        ],
        "thresholds": {
            "segment_min_runs": int(variables["segment_min_runs"]),
            "segment_min_days_with_runs": int(variables["segment_min_days_with_runs"]),
            "segment_max_run_seconds": int(variables["segment_max_run_seconds"]),
            "segment_max_timetable_ratio": float(variables["segment_max_timetable_ratio"]),
            "countdown_min_matched": int(variables["prediction_accuracy_min_matched"]),
        },
        "lines": [
            {
                "line_id": line.line_id,
                "line_name": line.line_name,
                "run_times": run_times_document(
                    line,
                    by_line_segments[line.line_id],
                    list(variables["segment_partial_id_lines"]),
                ),
                "countdown_drift": countdown_drift_document(line, by_line_drift[line.line_id]),
            }
            for line in sorted(lines, key=lambda line: line.line_id)
        ],
    }
