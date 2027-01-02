"""Command line for the late-trip checker.

    python -m mtd_late migrate
    python -m mtd_late grant-reader --role late_reader
    python -m mtd_late load [--line central ...] [--days 56] [--reload]
    python -m mtd_late serve

The database address comes from LATE_DATABASE_URL, never from an argument,
so it stays out of shell history and process lists.
"""

import argparse
import logging
import os
import subprocess
import sys
from datetime import UTC, datetime

import psycopg

from mtd_late import store
from mtd_late.lines import CHECKER_LINES
from mtd_late.londontime import london_date
from mtd_pg.migrate import connect

DEFAULT_LINES = CHECKER_LINES
# Far above a day of one line (about 23,000 passes on the Central); reaching it means the
# result was cut short, so the day is refused rather than loaded in part.
ROW_LIMIT = 2_000_000


def _conninfo() -> str:
    conninfo = os.environ.get("LATE_DATABASE_URL", "")
    if not conninfo:
        raise SystemExit("set LATE_DATABASE_URL")
    return conninfo


def _open() -> store.Conn:
    try:
        return connect(_conninfo(), autocommit=True)
    except psycopg.Error as exc:
        # The error's text names the server and the user, and the load's log
        # is public: say only what kind of error it was.
        raise SystemExit(f"cannot connect to the database ({type(exc).__name__})") from None


def _source_commit() -> str:
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return result.stdout.strip() or "unknown"


def _days(text: str) -> int:
    days = int(text)
    if not 1 <= days <= store.KEEP_DAYS:
        raise argparse.ArgumentTypeError(f"days must be from 1 to {store.KEEP_DAYS}")
    return days


def _load(args: argparse.Namespace) -> int:
    # Imported here so the web image, which has no boto3, can run the other commands.
    import boto3

    from mind_the_data.ops.athena import QueryResult, run_query
    from mtd_late.loader import run

    athena = boto3.client("athena")

    def query(sql: str) -> QueryResult:
        result = run_query(
            athena,
            sql,
            workgroup=args.workgroup,
            database=args.database,
            max_rows=ROW_LIMIT,
            timeout_s=600,
        )
        if len(result.rows) >= ROW_LIMIT:
            raise RuntimeError(f"query {result.query_id} reached {ROW_LIMIT} rows; not loaded")
        return result

    with _open() as conn:
        failures = run(
            conn,
            query,
            args.line or list(DEFAULT_LINES),
            today=london_date(datetime.now(UTC)),
            days=args.days,
            reload=args.reload,
            source_commit=_source_commit(),
        )
    return 1 if failures else 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from mtd_late.web import create_app

    app = create_app(os.environ.get("LATE_DATABASE_URL") or None)
    # No access log: uvicorn's would record each client's address and question.
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        access_log=False,
        proxy_headers=False,
        server_header=False,
        log_level="info",
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mtd_late", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply the store's migrations")
    grant = commands.add_parser("grant-reader", help="let the web service's user read the store")
    grant.add_argument("--role", required=True)
    load = commands.add_parser("load", help="load recent London days from Athena")
    load.add_argument(
        "--line",
        action="append",
        help="line id; repeat for more (default: every line in lines.CHECKER_LINES)",
    )
    load.add_argument(
        "--days",
        type=_days,
        default=store.KEEP_DAYS,
        help="days back to cover: the newest 3 are always read again, the rest only if missing",
    )
    load.add_argument("--reload", action="store_true", help="reload days already loaded")
    load.add_argument(
        "--workgroup", default=os.environ.get("DBT_ATHENA_WORKGROUP_PROD", "mind-the-data-prod")
    )
    load.add_argument(
        "--database", default=os.environ.get("DBT_ATHENA_SCHEMA_PROD", "mind_the_data_prod")
    )
    serve = commands.add_parser("serve", help="run the web service")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)

    if args.command == "migrate":
        with _open() as conn:
            print(f"applied: {', '.join(store.migrate(conn)) or 'nothing'}")
        return 0
    if args.command == "grant-reader":
        with _open() as conn:
            try:
                store.grant_reader(conn, args.role)
            except ValueError as exc:
                raise SystemExit(str(exc)) from None
        print(f"granted read access to {args.role}")
        return 0
    if args.command == "load":
        return _load(args)
    return _serve(args)


if __name__ == "__main__":
    sys.exit(main())
