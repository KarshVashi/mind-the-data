"""The fetch of status texts, with a stand-in for Athena: nothing here reaches AWS."""

from pathlib import Path
from typing import Any

import pytest

from mind_the_data.ops.athena import check_read_only
from mtd_review import fetch, load


class FakeAthena:
    """Just enough of the Athena client for run_query, returning fixed rows."""

    def __init__(self, columns: list[str], rows: list[list[str]]) -> None:
        self.columns = columns
        self.rows = rows
        self.started: list[dict[str, Any]] = []

    def start_query_execution(self, **kwargs: Any) -> dict[str, Any]:
        self.started.append(kwargs)
        return {"QueryExecutionId": "q-1"}

    def get_query_execution(self, **kwargs: Any) -> dict[str, Any]:
        return {"QueryExecution": {"Status": {"State": "SUCCEEDED"}, "Statistics": {}}}

    def get_paginator(self, name: str) -> "FakeAthena":
        return self

    def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
        def row(cells: list[str]) -> dict[str, Any]:
            return {"Data": [{"VarCharValue": cell} for cell in cells]}

        return [
            {
                "ResultSet": {
                    "ResultSetMetadata": {"ColumnInfo": [{"Name": c} for c in self.columns]},
                    "Rows": [row(self.columns), *(row(r) for r in self.rows)],
                }
            }
        ]


ROWS = [
    ["central line: minor delays due to train cancellations.", "central", "5031", "2026-11-05",
     "2026-11-14"],
    ["lioness line: no service due to infrastructure damage at harlesden.", "lioness", "61",
     "2026-11-09", "2026-11-09"],
]  # fmt: skip


def test_the_query_is_read_only_and_names_prod() -> None:
    query = fetch.QUERY.read_text()
    check_read_only(query)
    assert "mind_the_data_prod.int_line_minute_status" in query


def test_fetch_writes_a_csv_the_loader_reads(tmp_path: Path) -> None:
    athena = FakeAthena(list(fetch.COLUMNS), ROWS)
    result = fetch.fetch(athena)  # type: ignore[arg-type]
    assert athena.started[0]["WorkGroup"] == "mind-the-data-dev"
    out = tmp_path / "review" / "reason_texts.csv"
    fetch.write_csv(result.columns, result.rows, out)
    texts = load.read_texts(out)
    assert [(t.reason_text, t.minutes) for t in texts] == [(r[0], int(r[2])) for r in ROWS]
    assert list(tmp_path.joinpath("review").iterdir()) == [out]


def test_only_a_dev_workgroup() -> None:
    with pytest.raises(ValueError, match="dev workgroup"):
        fetch.fetch(FakeAthena(list(fetch.COLUMNS), ROWS), workgroup="primary")  # type: ignore[arg-type]


def test_a_cut_off_result_is_an_error() -> None:
    with pytest.raises(RuntimeError, match="more than 1 texts"):
        fetch.fetch(FakeAthena(list(fetch.COLUMNS), ROWS), max_rows=1)  # type: ignore[arg-type]


def test_other_columns_are_an_error() -> None:
    with pytest.raises(RuntimeError, match="unexpected columns"):
        fetch.fetch(FakeAthena(["reason_text", "minutes"], [["a", "1"]]))  # type: ignore[arg-type]


def test_a_failed_write_leaves_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("mtd_review.fetch.os.replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        fetch.write_csv(fetch.COLUMNS, ROWS, tmp_path / "reason_texts.csv")
    assert list(tmp_path.iterdir()) == []
