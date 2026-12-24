"""A throwaway Postgres cluster for the review desk tests.

With no Postgres programs the tests skip on a laptop, but fail when CI is
set, so CI cannot pass while testing nothing.
"""

import os
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import TupleRow

from mtd_review import cluster, db

TEST_DATABASE = "mtd_review_test"
# Causes the tests answer with, as the loader would add them from the seed.
SEED_CAUSES = ("Signal failures", "Faulty trains")


@pytest.fixture(scope="session")
def pg_cluster(tmp_path_factory: pytest.TempPathFactory) -> Iterator[cluster.Cluster]:
    bin_dir = cluster.find_bin_dir()
    if bin_dir is None:
        message = "no Postgres programs found (set PG_BIN, or install postgresql@16)"
        if os.environ.get("CI"):
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    # A socket path is limited to about 100 characters; the macOS temp path is long.
    socket_dir = Path(tempfile.mkdtemp(prefix="mtd-", dir="/tmp"))
    pg = cluster.Cluster(
        bin_dir=bin_dir,
        data_dir=tmp_path_factory.mktemp("pg") / "data",
        socket_dir=socket_dir,
    )
    try:
        pg.init()
        pg.start()
        yield pg
    finally:
        if pg.running():
            pg.stop()
        shutil.rmtree(socket_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def conninfo(pg_cluster: cluster.Cluster) -> str:
    """A database migrated from empty, once per run."""
    db.create_database(pg_cluster.conninfo("postgres"), TEST_DATABASE)
    info = pg_cluster.conninfo(TEST_DATABASE)
    with db.connect(info, autocommit=True) as conn:
        assert db.migrate(conn) == [path.stem for path in db.migration_files()]
        conn.execute(
            "insert into cause (cause, in_rule) select unnest(%s::text[]), true",
            (list(SEED_CAUSES),),
        )
    return info


@pytest.fixture
def conn(conninfo: str) -> Iterator[psycopg.Connection[TupleRow]]:
    """An autocommit connection to empty tables. Truncate gets past the append-only trigger."""
    with db.connect(conninfo, autocommit=True) as connection:
        connection.execute("truncate decision, prediction, reason")
        yield connection


@pytest.fixture
def new_db(pg_cluster: cluster.Cluster) -> Callable[[], str]:
    """Makes empty migrated databases, for tests that load files or rebuild from them."""

    def make() -> str:
        name = f"t_{uuid.uuid4().hex[:12]}"
        db.create_database(pg_cluster.conninfo("postgres"), name)
        info = pg_cluster.conninfo(name)
        with db.connect(info, autocommit=True) as connection:
            db.migrate(connection)
        return info

    return make


@pytest.fixture
def review_conn(new_db: Callable[[], str]) -> Iterator[psycopg.Connection[TupleRow]]:
    """An autocommit connection to a database of its own, with only the migration's causes."""
    with db.connect(new_db(), autocommit=True) as connection:
        yield connection
