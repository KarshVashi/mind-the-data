"""A throwaway Postgres cluster for a test session.

With no Postgres programs the tests skip on a laptop but fail when CI is
set, so CI cannot pass while testing nothing. initdb refuses to run as
root, so that is reported the same way.
"""

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NoReturn

import pytest

from mtd_pg.cluster import Cluster, find_bin_dir


def _cannot_run(message: str) -> NoReturn:
    if os.environ.get("CI"):
        pytest.fail(message, pytrace=False)
    pytest.skip(message)


@contextmanager
def throwaway_cluster(data_parent: Path) -> Iterator[Cluster]:
    """Start a cluster with its data under data_parent; stop it and remove its socket after."""
    bin_dir = find_bin_dir()
    if bin_dir is None:
        _cannot_run("no Postgres programs found (set PG_BIN, or install postgresql@16)")
    if os.geteuid() == 0:
        _cannot_run("initdb will not run as root; run the tests as a normal user")
    # A socket path is limited to about 100 characters; the macOS temp path is long.
    socket_dir = Path(tempfile.mkdtemp(prefix="mtd-", dir="/tmp"))
    pg = Cluster(bin_dir=bin_dir, data_dir=data_parent / "data", socket_dir=socket_dir)
    try:
        pg.init()
        pg.start()
        yield pg
    finally:
        if pg.initialised() and pg.running():
            pg.stop()
        shutil.rmtree(socket_dir, ignore_errors=True)
