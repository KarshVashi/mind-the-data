"""journey/{iso_week}.json, the journey block in meta/index.json, and step-free in station files."""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import ValidationError

from mind_the_data.publish import export, upload
from mind_the_data.publish.documents import Stamp
from mind_the_data.publish.journey import countdown_drift_document, run_times_document
from mind_the_data.publish.marts import (
    CountdownDriftRow,
    LineInfo,
    RecordedMarts,
    SegmentBandRow,
    queries,
)
from mind_the_data.publish.schemas import validate

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "marts"
STAMP = Stamp(generated_at=datetime(2026, 11, 16, 6, 30, tzinfo=UTC), git_sha="0123abc")
W46 = date(2026, 11, 9)


def docs(
    *, journey_enabled: bool = True, step_free_enabled: bool = True
) -> dict[str, dict[str, Any]]:
    _, outputs = export.build_outputs(
        RecordedMarts(FIXTURES),
        W46,
        STAMP,
        allow_incomplete=True,
        journey_enabled=journey_enabled,
        step_free_enabled=step_free_enabled,
    )
    return {o.path: o.document for o in outputs}


def _line(line_id: str, d: dict[str, Any]) -> dict[str, Any]:
    line: dict[str, Any] = next(x for x in d["lines"] if x["line_id"] == line_id)
    return line


def test_journey_file_per_complete_week_with_data_and_listed_in_the_index() -> None:
    d = docs()
    paths = sorted(p for p in d if p.startswith("journey/"))
    assert paths == ["journey/2026-W45.json", "journey/2026-W46.json"]
    block = d["meta/index.json"]["journey"]
    assert block["latest_week"] == "2026-W46"
    assert [w["path"] for w in block["weeks"]] == ["journey/2026-W46.json", "journey/2026-W45.json"]
    for path in paths:
        validate(d[path], "journey")


def test_every_line_is_listed_and_unfollowed_lines_say_why() -> None:
    doc = docs()["journey/2026-W46.json"]
    assert len(doc["lines"]) == 20
    for line_id in ("district", "elizabeth", "dlr", "windrush"):
        line = _line(line_id, doc)
        assert line["run_times"] == {
            "status": "not_measured",
            "reason": "vehicle_ids_not_followed",
            "is_partial_id_line": False,
            "segments": [],
        }
        assert line["countdown_drift"]["status"] == "not_measured"
        assert line["countdown_drift"]["reason"] == "vehicle_ids_not_followed"


def test_measured_segment_and_unmeasured_bands_never_read_as_zero() -> None:
    victoria = _line("victoria", docs()["journey/2026-W46.json"])["run_times"]
    assert victoria["status"] == "measured" and victoria["reason"] is None
    out = next(s for s in victoria["segments"] if s["direction"] == "outbound")
    am, weekend = out["bands"]
    assert am == {
        "time_band": "am_peak",
        "status": "measured",
        "reason": None,
        "runs": 120,
        "p50_seconds": 95,
        "p90_seconds": 130,
        "paired_share": 0.8215,
    }
    assert weekend["status"] == "not_measured" and weekend["reason"] == "too_few_runs"
    assert weekend["p50_seconds"] is None and weekend["p90_seconds"] is None
    inbound = next(s for s in victoria["segments"] if s["direction"] == "inbound")
    assert inbound["bands"][0]["reason"] == "no_runs" and inbound["bands"][0]["runs"] == 0


def test_shared_section_lines_are_withheld_and_partial_ids_flagged() -> None:
    doc = docs()["journey/2026-W46.json"]
    circle = _line("circle", doc)["run_times"]
    assert (circle["status"], circle["reason"]) == ("withheld", "shared_section_misfiled")
    assert circle["segments"][0]["bands"][0]["p50_seconds"] is None
    met = _line("metropolitan", doc)["run_times"]
    assert (met["status"], met["reason"], met["is_partial_id_line"]) == (
        "not_measured",
        "too_few_runs",
        True,
    )
    # A linked line with no row this week.
    jubilee = _line("jubilee", doc)["run_times"]
    assert (jubilee["status"], jubilee["reason"]) == ("not_measured", "no_runs_this_week")


def test_countdown_drift_hides_figures_below_the_minimum_and_in_partial_weeks() -> None:
    d = docs()
    drift = _line("victoria", d["journey/2026-W46.json"])["countdown_drift"]
    assert drift["status"] == "measured"
    two, five = drift["horizons"]
    assert (two["horizon_minutes"], two["status"], two["median_signed_error_seconds"]) == (
        2,
        "measured",
        6.0,
    )
    assert two["countdown_minute_seconds"] == 65.2
    assert (five["status"], five["reason"]) == ("not_measured", "too_few_matched")
    assert five["matched_predictions"] == 150
    assert five["median_abs_error_seconds"] is None and five["within_60s_share"] is None
    w45 = _line("victoria", d["journey/2026-W45.json"])["countdown_drift"]
    assert (w45["status"], w45["reason"]) == ("not_measured", "partial_week")
    assert w45["horizons"][0]["p90_abs_error_seconds"] is None
    jubilee = _line("jubilee", d["journey/2026-W46.json"])["countdown_drift"]
    assert (jubilee["status"], jubilee["reason"]) == ("not_measured", "no_arrivals_scored")


def test_time_bands_and_thresholds_come_from_the_seeds_and_vars() -> None:
    doc = docs()["journey/2026-W46.json"]
    assert doc["time_bands"][1] == {
        "time_band": "am_peak",
        "day_class": "weekday",
        "start": "07:00",
        "end": "10:00",
    }
    assert doc["time_bands"][-1]["end"] == "24:00"
    assert doc["thresholds"] == {
        "segment_min_runs": 30,
        "segment_min_days_with_runs": 7,
        "segment_max_run_seconds": 900,
        "segment_max_timetable_ratio": 2.5,
        "countdown_min_matched": 200,
    }
    assert doc["open_decisions"] == []


def test_journey_flag_off_writes_nothing_and_no_block() -> None:
    d = docs(journey_enabled=False)
    assert not [p for p in d if p.startswith("journey/")]
    assert "journey" not in d["meta/index.json"]
    validate(d["meta/index.json"], "index")


def test_line_status_rules_by_hand() -> None:
    line = LineInfo("victoria", "Victoria", "tube", "#00A3E0", False, links_by_vehicle_id=True)

    def band(status: str, reason: str | None) -> SegmentBandRow:
        return SegmentBandRow(
            W46,
            "victoria",
            "outbound",
            "A",
            "B",
            "am_peak",
            5,
            None,
            None,
            None,
            False,
            status,
            reason,
        )

    doc = run_times_document(line, [band("not_measured", "no_runs")])
    assert (doc["status"], doc["reason"]) == ("not_measured", "too_few_runs")

    def horizon(days: int, shown: bool) -> CountdownDriftRow:
        return CountdownDriftRow(
            W46, "victoria", 2, days, 10, 10, 1.0, 1.0, 1.0, 1.0, 1.0, 60.0, shown
        )

    assert countdown_drift_document(line, [horizon(7, False)])["reason"] == "too_few_matched"
    assert countdown_drift_document(line, [horizon(6, True)])["reason"] == "partial_week"
    assert countdown_drift_document(line, [horizon(7, True)])["status"] == "measured"


def test_journey_schema_ties_figures_to_status() -> None:
    doc = docs()["journey/2026-W46.json"]
    victoria = _line("victoria", doc)
    weekend = victoria["run_times"]["segments"][1]["bands"][1]
    assert weekend["status"] == "not_measured"
    weekend["p50_seconds"] = 0
    with pytest.raises(ValidationError):
        validate(doc, "journey")
    weekend["p50_seconds"] = None
    validate(doc, "journey")
    weekend["reason"] = None
    with pytest.raises(ValidationError):
        validate(doc, "journey")
    # D72: a band whose runs are far slower than the timetable is withheld.
    weekend["reason"] = "implausible_run_time"
    validate(doc, "journey")
    weekend["p50_seconds"] = 780
    with pytest.raises(ValidationError):
        validate(doc, "journey")
    weekend["p50_seconds"] = None
    weekend["reason"] = "too_few_runs"
    five = victoria["countdown_drift"]["horizons"][1]
    five["median_abs_error_seconds"] = 0
    with pytest.raises(ValidationError):
        validate(doc, "journey")


def test_partial_id_flag_comes_from_the_var_even_without_rows() -> None:
    met = LineInfo("metropolitan", "Metropolitan", "tube", "#840B55", False, True, True)
    doc = run_times_document(met, [], ["metropolitan"])
    assert doc["is_partial_id_line"] is True and doc["reason"] == "no_runs_this_week"


def test_journey_upload_rule() -> None:
    assert upload.classify("journey/2026-W46.json") == (upload.JSON, upload.SHORT_CACHE)
    with pytest.raises(upload.UploadError):
        upload.classify("journey/latest.json")


def test_journey_history_is_bounded_to_the_export_week() -> None:
    sql = queries("db", W46, W46)
    assert "between date '2026-09-28' and date '2026-11-09'" in sql["segment_run_times"]
    assert "between date '2026-09-28' and date '2026-11-09'" in sql["countdown_drift"]


def test_cli_flags_come_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ["--week", "2026-W46", "--recorded", str(FIXTURES), "--no-cards", "--allow-incomplete"]
    for var in (
        export.STATIONS_ENABLED_VAR,
        export.JOURNEY_ENABLED_VAR,
        export.STEP_FREE_ENABLED_VAR,
    ):
        monkeypatch.delenv(var, raising=False)
    assert export.main([*args, "--out-dir", str(tmp_path / "off")]) == 0
    assert not (tmp_path / "off" / "journey").exists()
    monkeypatch.setenv(export.STATIONS_ENABLED_VAR, "true")
    monkeypatch.setenv(export.JOURNEY_ENABLED_VAR, "true")
    monkeypatch.setenv(export.STEP_FREE_ENABLED_VAR, "true")
    assert export.main([*args, "--out-dir", str(tmp_path / "on")]) == 0
    assert (tmp_path / "on" / "journey" / "2026-W46.json").exists()
    assert '"step_free_history"' in (tmp_path / "on" / "stations" / "940GZZLUOXC.json").read_text()


# ---- Step-free outages in the station files (D73) --------------------------


def test_step_free_summary_and_history() -> None:
    d = docs()
    oxc = d["stations/940GZZLUOXC.json"]
    assert oxc["summary"]["step_free"] == {
        "status": "outage_seen",
        "outage_hours_seen": 40.0,
        "planned_hours_seen": 8.0,
        "unplanned_hours_seen": 32.0,
        "missing_hours_inside": 0.25,
        "episodes": 2,
        "episodes_started": 1,
        "repeat_offender": None,
        "observed_share": 0.97,
    }
    assert [w["iso_week"] for w in oxc["step_free_history"]] == ["2026-W45", "2026-W46"]
    bnk = d["stations/940GZZLUBNK.json"]
    unobserved = bnk["step_free_history"][0]
    assert unobserved["status"] == "not_observed"
    assert unobserved["outage_hours_seen"] is None and unobserved["episodes"] is None
    assert bnk["summary"]["step_free"]["status"] == "none_seen"
    # No row at all for the station: null, unknown.
    assert d["stations/910GKNGX.json"]["summary"]["step_free"] is None
    assert d["stations/910GKNGX.json"]["step_free_history"] == []
    index = {s["naptan_id"]: s for s in d["stations/index.json"]["stations"]}
    assert index["940GZZLUOXC"]["summary"]["step_free"]["status"] == "outage_seen"
    validate(oxc, "station")
    validate(d["stations/index.json"], "station_index")


def test_step_free_flag_off_leaves_the_keys_out() -> None:
    d = docs(step_free_enabled=False)
    oxc = d["stations/940GZZLUOXC.json"]
    assert "step_free_history" not in oxc and "step_free" not in oxc["summary"]
    validate(oxc, "station")


def test_station_schema_rejects_zero_hours_when_not_observed() -> None:
    bnk = docs()["stations/940GZZLUBNK.json"]
    week = bnk["step_free_history"][0]
    assert week["status"] == "not_observed"
    week["outage_hours_seen"] = 0
    with pytest.raises(ValidationError):
        validate(bnk, "station")
    week["outage_hours_seen"] = None
    validate(bnk, "station")
    bnk["summary"]["step_free"]["outage_hours_seen"] = 2.0  # none_seen with hours
    with pytest.raises(ValidationError):
        validate(bnk, "station")
