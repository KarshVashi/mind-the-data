"""Command line for the late-trip checker.

    python -m mtd_late migrate
    python -m mtd_late grant-reader --role late_reader
    python -m mtd_late load [--line central] [--days 3] [--reload]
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

from mtd_late import store
from mtd_late.londontime import london_date
from mtd_pg.migrate import connect

DEFAULT_LINES = ("central",)


def _conninfo() -> str:
    conninfo = os.environ.get("LATE_DATABASE_URL", "")
    if not conninfo:
        raise SystemExit("set LATE_DATABASE_URL")
    return conninfo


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
        return run_query(
            athena,
            sql,
            workgroup=args.workgroup,
            database=args.database,
            max_rows=2_000_000,
            timeout_s=600,
        )

    with connect(_conninfo(), autocommit=True) as conn:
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
    load.add_argument("--line", action="append", help="line id; repeat for more (default central)")
    load.add_argument("--days", type=_days, default=3, help="how many days back to cover")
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
        with connect(_conninfo(), autocommit=True) as conn:
            print(f"applied: {', '.join(store.migrate(conn)) or 'nothing'}")
        return 0
    if args.command == "grant-reader":
        with connect(_conninfo(), autocommit=True) as conn:
            store.grant_reader(conn, args.role)
        print(f"granted read access to {args.role}")
        return 0
    if args.command == "load":
        return _load(args)
    return _serve(args)


if __name__ == "__main__":
    sys.exit(main())
