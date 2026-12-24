"""The migration runner: applies numbered SQL files once, each all or nothing."""

import uuid
from pathlib import Path

import psycopg
import pytest

from mtd_review import cluster, db


@pytest.fixture
def empty_db(pg_cluster: cluster.Cluster) -> str:
    name = f"runner_{uuid.uuid4().hex[:8]}"
    db.create_database(pg_cluster.conninfo("postgres"), name)
    return pg_cluster.conninfo(name)


def tables(conn: psycopg.Connection[tuple[object, ...]]) -> set[str]:
    rows = conn.execute("select tablename from pg_tables where schemaname = 'public'")
    return {str(row[0]) for row in rows}


def test_second_run_applies_nothing(empty_db: str) -> None:
    with db.connect(empty_db, autocommit=True) as conn:
        assert db.migrate(conn) == ["0001_schema"]
        assert db.migrate(conn) == []


def test_failed_migration_leaves_nothing_behind(empty_db: str, tmp_path: Path) -> None:
    (tmp_path / "0001_good.sql").write_text("create table kept (id int);")
    (tmp_path / "0002_bad.sql").write_text("create table dropped (id int); select no_such_fn();")
    with db.connect(empty_db, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.UndefinedFunction):
            db.migrate(conn, tmp_path)
        assert tables(conn) == set()
        (tmp_path / "0002_bad.sql").write_text("create table added (id int);")
        assert db.migrate(conn, tmp_path) == ["0001_good", "0002_bad"]
        assert tables(conn) == {"schema_migration", "kept", "added"}


def test_only_numbered_files_are_migrations(tmp_path: Path) -> None:
    for name in ("0001_a.sql", "001_b.sql", "0002_c.txt", "notes.sql", "0003_d.sql"):
        (tmp_path / name).write_text("")
    assert [path.name for path in db.migration_files(tmp_path)] == ["0001_a.sql", "0003_d.sql"]


def test_needs_autocommit(empty_db: str) -> None:
    with db.connect(empty_db) as conn, pytest.raises(ValueError):
        db.migrate(conn)
