"""The ops-daily `published` job runs with `uv run --no-dev`, so no jsonschema."""

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops_published.py"

_PROBE = """
import runpy, sys
sys.modules["jsonschema"] = None  # makes `import jsonschema` raise ImportError
sys.modules["referencing"] = None
ns = runpy.run_path({script!r}, run_name="not_main")
assert ns["SCHEMA_VERSION"]
assert "mind_the_data.publish.schemas" not in sys.modules
"""


def test_ops_published_imports_without_jsonschema() -> None:
    result = subprocess.run(
        [sys.executable, "-c", _PROBE.format(script=str(SCRIPT))],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
