"""A migrated late-trip store on the session's throwaway cluster, emptied for each test."""

from collections.abc import Iterator

import psycopg
import pytest
from psycopg.rows import TupleRow

from mtd_late import store
from mtd_pg.cluster import Cluster
from mtd_pg.migrate import connect, create_database

TEST_DATABASE = "late_test"
READER = "late_web_reader"
TABLES = (
    "line",
    "station",
    "route_stop",
    "service_hours",
    "station_day",
    "status",
    "poll_gap",
    "load_run",
)


@pytest.fixture(scope="session")
def store_conninfo(pg_cluster: Cluster) -> str:
    create_database(pg_cluster.conninfo("postgres"), TEST_DATABASE)
    conninfo = pg_cluster.conninfo(TEST_DATABASE)
    with connect(conninfo, autocommit=True) as conn:
        store.migrate(conn)
    return conninfo


@pytest.fixture(scope="session")
def reader_conninfo(pg_cluster: Cluster, store_conninfo: str) -> str:
    """The store as the web service sees it: a user that can only select."""
    with connect(store_conninfo, autocommit=True) as conn:
        conn.execute(f"create role {READER} login")
        store.grant_reader(conn, READER)
    return pg_cluster.conninfo(TEST_DATABASE, user=READER)


@pytest.fixture
def conn(store_conninfo: str) -> Iterator[psycopg.Connection[TupleRow]]:
    """An autocommit connection to an empty store."""
    with connect(store_conninfo, autocommit=True) as connection:
        connection.execute(f"truncate {', '.join(TABLES)}")
        yield connection
