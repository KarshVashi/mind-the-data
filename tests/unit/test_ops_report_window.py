"""The daytime report skips, rather than failing, when a late run is out of hours."""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops_report.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ops_report", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_late_run_exits_4_without_reading_anything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _load()
    monkeypatch.setattr(report, "utc_now", lambda: datetime(2026, 12, 1, 1, 32, tzinfo=UTC))

    def boom(now: datetime) -> list[object]:
        raise AssertionError("the check must not read raw outside the window")

    monkeypatch.setattr(report, "daytime", boom)
    out = tmp_path / "report.md"

    assert report.main(["daytime", "--out", str(out)]) == report.OUTSIDE_WINDOW == 4
    assert "outside" in capsys.readouterr().out
    assert not out.exists()


def test_ignore_window_runs_the_check(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    report = _load()
    monkeypatch.setattr(report, "utc_now", lambda: datetime(2026, 12, 1, 1, 32, tzinfo=UTC))
    monkeypatch.setattr(report, "daytime", lambda now: [])
    out = tmp_path / "report.md"

    assert report.main(["daytime", "--ignore-window", "--out", str(out)]) == 0
    assert out.exists()
