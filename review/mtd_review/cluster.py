"""Find the Postgres programs and run a private cluster on a Unix socket.

The cluster never listens on TCP. The real one lives in
~/.local/share/mtd-review/ with its socket beside its data; tests start a
throwaway one with a short socket directory under /tmp, because a socket
path is limited to about 100 characters and the macOS temp path is long.
"""

import glob
import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from psycopg.conninfo import make_conninfo

REQUIRED = ("initdb", "pg_ctl")
SUPERUSER = "postgres"
DATABASE = "mtd_review"
# Searched in this order; within each, the newest major version wins.
SEARCH_GLOBS = (
    "/usr/lib/postgresql/*/bin",
    "/opt/homebrew/opt/postgresql@*/bin",
    "/usr/local/opt/postgresql@*/bin",
)


def default_home() -> Path:
    """Where the owner's database lives: private, and not under /tmp, which macOS clears."""
    return Path.home() / ".local" / "share" / "mtd-review"


def _has_programs(directory: Path) -> bool:
    return all(os.access(directory / name, os.X_OK) for name in REQUIRED)


def _version_key(directory: str) -> tuple[int, str]:
    digits = "".join(ch for ch in Path(directory).parent.name if ch.isdigit())
    return (int(digits) if digits else 0, directory)


def find_bin_dir(
    environ: Mapping[str, str] | None = None, search_globs: Sequence[str] = SEARCH_GLOBS
) -> Path | None:
    """The directory holding initdb and pg_ctl: PG_BIN, then PATH, then the usual places."""
    env = os.environ if environ is None else environ
    if env.get("PG_BIN"):
        explicit = Path(env["PG_BIN"])
        # A wrong PG_BIN is a mistake to report, not a reason to skip the tests.
        if not _has_programs(explicit):
            raise FileNotFoundError(f"PG_BIN={explicit} does not hold initdb and pg_ctl")
        return explicit
    on_path = shutil.which("pg_ctl", path=env.get("PATH", ""))
    if on_path and _has_programs(Path(on_path).parent):
        return Path(on_path).parent
    for pattern in search_globs:
        for found in sorted(glob.glob(pattern), key=_version_key, reverse=True):
            if _has_programs(Path(found)):
                return Path(found)
    return None


@dataclass(frozen=True)
class Cluster:
    bin_dir: Path
    data_dir: Path
    socket_dir: Path

    @property
    def log_file(self) -> Path:
        return self.data_dir / "server.log"

    def _run(self, program: str, *args: str) -> subprocess.CompletedProcess[str]:
        # On macOS the postmaster refuses to start without a valid LC_ALL
        # ("postmaster became multithreaded during startup").
        return subprocess.run(
            [str(self.bin_dir / program), *args],
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, "LC_ALL": "C"},
        )

    def initialised(self) -> bool:
        return (self.data_dir / "PG_VERSION").exists()

    def init(self) -> None:
        """Create the cluster: UTF-8, socket only, UTC, reachable by its owner alone."""
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        result = self._run(
            "initdb",
            "--pgdata",
            str(self.data_dir),
            "--username",
            SUPERUSER,
            "--encoding",
            "UTF8",
            "--locale",
            "C",
            "--auth",
            "trust",
        )
        if result.returncode != 0:
            raise RuntimeError(f"initdb failed: {result.stderr.strip()}")
        settings = (
            "\n# mtd-review: no TCP, a private socket, times in UTC.\n"
            "listen_addresses = ''\n"
            f"unix_socket_directories = '{str(self.socket_dir).replace("'", "''")}'\n"
            "unix_socket_permissions = 0700\n"
            "timezone = 'UTC'\n"
        )
        with (self.data_dir / "postgresql.conf").open("a") as conf:
            conf.write(settings)

    def running(self) -> bool:
        return self._run("pg_ctl", "status", "--pgdata", str(self.data_dir)).returncode == 0

    def start(self) -> None:
        self.socket_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        result = self._run(
            "pg_ctl",
            "start",
            "--pgdata",
            str(self.data_dir),
            "--log",
            str(self.log_file),
            "--wait",
        )
        if result.returncode != 0:
            raise RuntimeError(f"pg_ctl start failed; see {self.log_file}")

    def stop(self) -> None:
        result = self._run(
            "pg_ctl", "stop", "--pgdata", str(self.data_dir), "--mode", "fast", "--wait"
        )
        if result.returncode != 0:
            raise RuntimeError(f"pg_ctl stop failed: {result.stderr.strip()}")

    def ensure_running(self) -> None:
        if not self.initialised():
            self.init()
        if not self.running():
            self.start()

    def conninfo(self, dbname: str = DATABASE) -> str:
        return make_conninfo(host=str(self.socket_dir), user=SUPERUSER, dbname=dbname)


def home_cluster(bin_dir: Path, home: Path | None = None) -> Cluster:
    """The owner's cluster, with its socket beside its data."""
    root = default_home() if home is None else home
    return Cluster(bin_dir=bin_dir, data_dir=root / "data", socket_dir=root)
