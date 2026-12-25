"""The migration runner: applies a tool's numbered SQL files once, each run all or nothing."""

import uuid
from pathlib import Path

import psycopg
import pytest

from mtd_pg import migrate
from mtd_pg.cluster import Cluster

LOCK = 1


@pytest.fixture
def empty_db(pg_cluster: Cluster) -> str:
    name = f"runner_{uuid.uuid4().hex[:8]}"
    migrate.create_database(pg_cluster.conninfo("postgres"), name)
    return pg_cluster.conninfo(name)


def tables(conn: psycopg.Connection[tuple[object, ...]]) -> set[str]:
    rows = conn.execute("select tablename from pg_tables where schemaname = 'public'")
    return {str(row[0]) for row in rows}


def test_second_run_applies_nothing(empty_db: str, tmp_path: Path) -> None:
    (tmp_path / "0001_first.sql").write_text("create table first (id int);")
    with migrate.connect(empty_db, autocommit=True) as conn:
        assert migrate.migrate(conn, tmp_path, lock_id=LOCK) == ["0001_first"]
        assert migrate.migrate(conn, tmp_path, lock_id=LOCK) == []


def test_failed_migration_leaves_nothing_behind(empty_db: str, tmp_path: Path) -> None:
    (tmp_path / "0001_good.sql").write_text("create table kept (id int);")
    (tmp_path / "0002_bad.sql").write_text("create table dropped (id int); select no_such_fn();")
    with migrate.connect(empty_db, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.UndefinedFunction):
            migrate.migrate(conn, tmp_path, lock_id=LOCK)
        assert tables(conn) == set()
        (tmp_path / "0002_bad.sql").write_text("create table added (id int);")
        assert migrate.migrate(conn, tmp_path, lock_id=LOCK) == ["0001_good", "0002_bad"]
        assert tables(conn) == {"schema_migration", "kept", "added"}


def test_only_numbered_files_are_migrations(tmp_path: Path) -> None:
    for name in ("0001_a.sql", "001_b.sql", "0002_c.txt", "notes.sql", "0003_d.sql"):
        (tmp_path / name).write_text("")
    assert [p.name for p in migrate.migration_files(tmp_path)] == ["0001_a.sql", "0003_d.sql"]


def test_needs_autocommit(empty_db: str, tmp_path: Path) -> None:
    with migrate.connect(empty_db) as conn, pytest.raises(ValueError):
        migrate.migrate(conn, tmp_path, lock_id=LOCK)


def test_database_owner_is_set(pg_cluster: Cluster) -> None:
    admin = pg_cluster.conninfo("postgres")
    with migrate.connect(admin, autocommit=True) as conn:
        conn.execute("create role owner_check login")
    name = f"owned_{uuid.uuid4().hex[:8]}"
    migrate.create_database(admin, name, owner="owner_check")
    with migrate.connect(admin, autocommit=True) as conn:
        row = conn.execute(
            "select pg_get_userbyid(datdba) from pg_database where datname = %s", (name,)
        ).fetchone()
    assert row == ("owner_check",)
