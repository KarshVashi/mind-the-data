"""Serve the review desk on this laptop only.

    make review

Starts the review database if it is not running, then serves the page and
the API on 127.0.0.1. There is deliberately no option to listen elsewhere.
"""

import argparse

import uvicorn

from mind_the_data.common.telemetry import configure_logging
from mtd_review import rule
from mtd_review.app import create_app
from mtd_review.local import home, open_home

HOST = "127.0.0.1"
PORT = 8765


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="mtd_review", description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--port", type=int, default=PORT, choices=range(1024, 65536), metavar="PORT"
    )
    parser.add_argument(
        "--docs", action="store_true", help="serve /docs, which loads scripts from a public CDN"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging()
    with open_home() as conn:
        conninfo = conn.info.dsn
    app = create_app(conninfo, judge=rule.judge(), docs=args.docs)
    print(f"review desk on http://{HOST}:{args.port}/ (database in {home()})", flush=True)
    # access_log off: the app writes its own line per request, without the text or note.
    uvicorn.run(app, host=HOST, port=args.port, access_log=False, log_config=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
