"""late-keepalive.yml: keeps the checker awake by day without waking the database."""

import itertools
import re
from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "late-keepalive.yml"
FREE_HOURS_A_MONTH = 750
IDLE_MINUTES = 15


def load() -> dict[Any, Any]:
    data: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text())
    return data


def cron() -> list[str]:
    # PyYAML reads the bare key `on` as True.
    (entry,) = load()[True]["schedule"]
    fields: list[str] = entry["cron"].split()
    return fields


def expand(field: str, top: int) -> list[int]:
    # Only the forms this file uses: a-b, a-b/step, and a single number.
    match = re.fullmatch(r"(\d+)(?:-(\d+))?(?:/(\d+))?", field)
    assert match, f"unsupported cron field {field!r}"
    start = int(match[1])
    end = int(match[2]) if match[2] else (top if match[3] else start)
    return list(range(start, end + 1, int(match[3] or 1)))


def ping_step() -> str:
    (step,) = load()["jobs"]["ping"]["steps"]
    run: str = step["run"]
    return run


def test_asks_only_for_the_route_that_skips_the_database() -> None:
    text = WORKFLOW.read_text()
    assert "https://late.karshvashi.com/live" in text
    assert "/health" not in text and "/trips" not in text


def test_needs_no_permissions_or_secrets() -> None:
    assert load()["permissions"] == {}
    assert "secrets." not in WORKFLOW.read_text()


def test_no_gap_between_pings_reaches_the_idle_limit() -> None:
    minutes = expand(cron()[0], 59)
    gaps = [b - a for a, b in itertools.pairwise(minutes)]
    gaps.append(60 - minutes[-1] + minutes[0])
    assert max(gaps) < IDLE_MINUTES
    assert minutes[0] != 0, "off the hour, when GitHub's scheduler is busiest"


def test_awake_hours_fit_the_free_plan_with_room_to_spare() -> None:
    minute_field, hour_field = cron()[:2]
    hours = expand(hour_field, 23)
    last_ping = max(expand(minute_field, 59))
    # Awake from the first ping of the day until IDLE_MINUTES after the last.
    awake_minutes = (
        (hours[-1] - hours[0]) * 60 + last_ping + IDLE_MINUTES - min(expand(minute_field, 59))
    )
    monthly = awake_minutes / 60 * 31
    assert monthly <= FREE_HOURS_A_MONTH * 0.8
    assert 7 in hours and 22 in hours, "covers the morning and evening peaks"


def test_the_job_outlasts_curls_worst_case() -> None:
    run = ping_step()
    max_time = int(re.search(r"--max-time (\d+)", run)[1])  # type: ignore[index]
    retries = int(re.search(r"--retry (\d+)", run)[1])  # type: ignore[index]
    delay = int(re.search(r"--retry-delay (\d+)", run)[1])  # type: ignore[index]
    worst = max_time * (retries + 1) + delay * retries
    assert worst < load()["jobs"]["ping"]["timeout-minutes"] * 60
    assert max_time >= 70, "the first request has to wait out a cold start"


def test_a_failed_request_warns_instead_of_failing_the_run() -> None:
    run = ping_step()
    assert "::warning" in run
    assert "exit 1" not in run
