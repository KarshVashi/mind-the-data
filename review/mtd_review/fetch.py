"""Fetch the distinct disrupted status texts from prod, read-only, into a CSV.

    AWS_PROFILE=mtd-dev make review-fetch

The owner runs this: it reads prod through the dev workgroup, as
scripts/post_snapshot.py does, and Athena's read-only check refuses anything
but a single SELECT. The CSV goes to build/, which git ignores. first_seen
and last_seen are London dates. The query reads every day there is, so if it
ever passes the dev workgroup's scan limit it fails rather than returning
part of the texts.
"""

import argparse
import csv
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from mind_the_data.ops.athena import QueryResult, run_query
from mind_the_data.publish.export import DEFAULT_WORKGROUP
from mtd_review.rule import REPO_ROOT

if TYPE_CHECKING:
    from mypy_boto3_athena import AthenaClient

QUERY = REPO_ROOT / "review" / "reason_texts.sql"
OUT = REPO_ROOT / "build" / "review" / "reason_texts.csv"
COLUMNS = ("reason_text", "line_ids", "minutes", "first_seen", "last_seen")
WORKGROUP = DEFAULT_WORKGROUP
DATABASE = "mind_the_data_dev"
# November gave 179 texts in ten days; this leaves room for years of them.
MAX_ROWS = 20_000


def fetch(
    athena: "AthenaClient",
    *,
    workgroup: str = WORKGROUP,
    database: str = DATABASE,
    max_rows: int = MAX_ROWS,
) -> QueryResult:
    if not workgroup.endswith("-dev"):
        raise ValueError("queries run only through a dev workgroup (read-only)")
    # One row past the limit, so a cut-off result is an error, not a short file.
    result = run_query(
        athena, QUERY.read_text(), workgroup=workgroup, database=database, max_rows=max_rows + 1
    )
    if tuple(result.columns) != COLUMNS:
        raise RuntimeError(f"unexpected columns {result.columns}; expected {list(COLUMNS)}")
    if len(result.rows) > max_rows:
        raise RuntimeError(f"more than {max_rows} texts; raise --max-rows")
    return result


def write_csv(columns: Sequence[str], rows: Sequence[Sequence[str | None]], out: Path) -> None:
    """Write the whole file or nothing, so a failed run never leaves half a file."""
    out.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=out.parent, prefix=f".{out.name}.")
    try:
        with os.fdopen(handle, "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(["" if cell is None else cell for cell in row] for row in rows)
        os.replace(temp, out)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--workgroup", default=WORKGROUP)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--max-rows", type=int, default=MAX_ROWS)
    args = parser.parse_args(argv)
    import boto3  # Here, so the tests import this module without an AWS client.

    result = fetch(
        boto3.client("athena"),
        workgroup=args.workgroup,
        database=args.database,
        max_rows=args.max_rows,
    )
    write_csv(result.columns, result.rows, args.out)
    print(
        f"{len(result.rows)} texts to {args.out}"
        f" ({result.bytes_scanned / 1e6:.0f} MB scanned, query {result.query_id})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
