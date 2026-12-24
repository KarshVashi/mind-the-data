"""Connections and migrations: plain SQL through psycopg, no ORM.

Migrations are hand-written SQL files in migrations/, named NNNN_name.sql and
applied in order, each with its row in schema_migration, in one transaction.
There is no downgrade: the database can always be rebuilt from the saved CSV.
"""

from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow

MIGRATIONS = Path(__file__).parent / "migrations"
# Any fixed number will do; it only has to be the same for every caller, so
# two processes starting at once cannot apply the same migration twice.
MIGRATION_LOCK = 80_021


def connect(conninfo: str, *, autocommit: bool = False) -> psycopg.Connection[TupleRow]:
    return psycopg.connect(conninfo, autocommit=autocommit)


def create_database(admin_conninfo: str, name: str) -> None:
    """Create a UTF-8 database if it is missing. The admin connection is to another database."""
    with connect(admin_conninfo, autocommit=True) as conn:
        exists = conn.execute("select 1 from pg_database where datname = %s", (name,)).fetchone()
        if exists is None:
            conn.execute(
                sql.SQL("create database {} encoding 'UTF8' template template0").format(
                    sql.Identifier(name)
                )
            )


def migration_files(directory: Path = MIGRATIONS) -> list[Path]:
    return sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def migrate(conn: psycopg.Connection[TupleRow], directory: Path = MIGRATIONS) -> list[str]:
    """Apply every migration not yet applied. Returns the versions applied now.

    Needs an autocommit connection, so the transaction below is a real one
    that commits, not a savepoint inside the caller's.
    """
    if not conn.autocommit:
        raise ValueError("migrate needs an autocommit connection")
    applied_now: list[str] = []
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        conn.execute(
            "create table if not exists schema_migration ("
            " version text primary key,"
            " applied_at timestamptz not null default now())"
        )
        done = {row[0] for row in conn.execute("select version from schema_migration")}
        for path in migration_files(directory):
            if path.stem in done:
                continue
            # Bytes because execute() takes a literal string, bytes or a
            # composed query; with no parameters every statement in it runs.
            conn.execute(path.read_bytes())
            conn.execute("insert into schema_migration (version) values (%s)", (path.stem,))
            applied_now.append(path.stem)
    return applied_now
