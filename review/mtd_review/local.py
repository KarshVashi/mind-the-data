"""The owner's review database: started if it is not running, created and migrated if new.

It lives in ~/.local/share/mtd-review/. MTD_REVIEW_HOME points elsewhere, for
a trial run that must not touch the real answers.
"""

import os
from pathlib import Path

import psycopg
from psycopg.rows import TupleRow

from mtd_review import cluster, db


def home() -> Path:
    override = os.environ.get("MTD_REVIEW_HOME")
    return Path(override) if override else cluster.default_home()


def open_home(root: Path | None = None) -> psycopg.Connection[TupleRow]:
    """An autocommit connection to the migrated review database."""
    bin_dir = cluster.find_bin_dir()
    if bin_dir is None:
        raise SystemExit("no Postgres programs found (set PG_BIN, or brew install postgresql@16)")
    pg = cluster.home_cluster(bin_dir, home() if root is None else root)
    pg.ensure_running()
    db.create_database(pg.conninfo("postgres"), cluster.DATABASE)
    conn = db.connect(pg.conninfo(), autocommit=True)
    db.migrate(conn)
    return conn


def main() -> int:
    with open_home():
        print(f"review database running in {home()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
