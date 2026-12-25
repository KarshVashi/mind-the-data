"""Where the Postgres programs are looked for, and in what order."""

from pathlib import Path

import pytest

from mtd_pg.cluster import Cluster, find_bin_dir


def fake_bin(directory: Path) -> Path:
    directory.mkdir(parents=True)
    for name in ("initdb", "pg_ctl"):
        program = directory / name
        program.write_text("#!/bin/sh\n")
        program.chmod(0o755)
    return directory


def test_pg_bin_beats_path(tmp_path: Path) -> None:
    chosen = fake_bin(tmp_path / "chosen")
    on_path = fake_bin(tmp_path / "on_path")
    env = {"PG_BIN": str(chosen), "PATH": str(on_path)}
    assert find_bin_dir(env, search_globs=()) == chosen


def test_wrong_pg_bin_is_an_error_not_a_skip(tmp_path: Path) -> None:
    fake_bin(tmp_path / "on_path")
    env = {"PG_BIN": str(tmp_path / "missing"), "PATH": str(tmp_path / "on_path")}
    with pytest.raises(FileNotFoundError):
        find_bin_dir(env, search_globs=())


def test_path_beats_the_usual_places(tmp_path: Path) -> None:
    on_path = fake_bin(tmp_path / "on_path")
    fake_bin(tmp_path / "opt" / "postgresql@16" / "bin")
    env = {"PATH": str(on_path)}
    assert find_bin_dir(env, search_globs=[str(tmp_path / "opt/postgresql@*/bin")]) == on_path


def test_newest_major_version_wins(tmp_path: Path) -> None:
    for version in ("9", "16", "17"):
        fake_bin(tmp_path / "opt" / f"postgresql@{version}" / "bin")
    found = find_bin_dir({"PATH": ""}, search_globs=[str(tmp_path / "opt/postgresql@*/bin")])
    assert found == tmp_path / "opt" / "postgresql@17" / "bin"


def test_nothing_found(tmp_path: Path) -> None:
    assert find_bin_dir({"PATH": str(tmp_path)}, search_globs=()) is None


def test_the_cluster_listens_on_its_socket_only(pg_cluster: Cluster) -> None:
    settings = (pg_cluster.data_dir / "postgresql.conf").read_text()
    assert "listen_addresses = ''" in settings
    assert "timezone = 'UTC'" in settings
    assert pg_cluster.running()
