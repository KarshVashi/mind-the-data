"""The daily load: copy each line's recent London days from the prod tables into the store.

Run by transform-daily after the station build, as its last step: a failure
there is a warning, and nothing else depends on this (ADR-022). Each day is
read from Athena first and then written in one transaction.
"""

import json
import logging
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date, timedelta
from itertools import islice

from mtd_late import seeds, store
from mtd_late.causes import compile_patterns
from mtd_late.lines import REFUND_MINUTES
from mtd_late.londontime import bank_holidays, day_kind, holidays_listed_through
from mtd_late.source import DayData, Query, check_line_id, read_day, read_reference

log = logging.getLogger("mtd_late.loader")

# The station models rebuild recent days, so the newest few are always
# reloaded; older days are loaded once, when missing.
REFRESH_DAYS = 3
# Station passes start with network-wide arrivals (M8).
FIRST_DAY = date(2026, 11, 17)
# Days read from Athena at once. Each day is three queries of about five
# seconds, mostly waiting, so a backfill of every line goes several times
# faster; writes stay one at a time on the one connection.
READERS = 6


def plan_days(
    today: date,
    days: int,
    loaded: set[date],
    *,
    reload: bool = False,
    refresh: int = REFRESH_DAYS,
    first: date = FIRST_DAY,
) -> list[date]:
    """The days to load, newest first: of the `days` complete London days before today
    (none before `first`), the newest `refresh` always, the rest when not yet loaded."""
    planned: list[date] = []
    for back in range(1, days + 1):
        day = today - timedelta(days=back)
        if day < first:
            break
        if reload or back <= refresh or day not in loaded:
            planned.append(day)
    return planned


def _emit(event: str, **fields: object) -> None:
    log.info(json.dumps({"event": event, **fields}, default=str))


def read_days(
    query: Query, line_id: str, days: Sequence[date], *, readers: int = READERS
) -> Iterator[tuple[date, DayData | Exception, float]]:
    """Each planned day's data, or the error reading it, in plan order, with seconds spent.

    At most twice `readers` days are read ahead of the writes, so a slow write
    does not pile up days in memory, and leaving early cancels the queued reads.
    """

    def timed(day: date) -> tuple[DayData | Exception, float]:
        started = time.perf_counter()
        try:
            return read_day(query, line_id, day), time.perf_counter() - started
        except Exception as exc:  # noqa: BLE001 - reported with its day, not raised
            return exc, time.perf_counter() - started

    workers = max(1, readers)
    pool = ThreadPoolExecutor(max_workers=workers)
    pending: deque[tuple[date, Future[tuple[DayData | Exception, float]]]] = deque()
    queue = iter(days)
    try:
        for day in islice(queue, 2 * workers):
            pending.append((day, pool.submit(timed, day)))
        while pending:
            day, future = pending.popleft()
            for following in islice(queue, 1):
                pending.append((following, pool.submit(timed, following)))
            data, seconds = future.result()
            yield day, data, seconds
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def _error(exc: Exception) -> dict[str, object]:
    """What a failure log line says: the error's class and Postgres state, not its text.

    The workflow log is public, and a connection error's text names the
    database server and user.
    """
    return {"error": type(exc).__name__, "sqlstate": getattr(exc, "sqlstate", None)}


def load_line(
    conn: store.Conn,
    query: Query,
    line_id: str,
    *,
    today: date,
    days: int,
    reload: bool,
    source_commit: str,
    clock: Callable[[], float] = time.perf_counter,
    readers: int = READERS,
) -> int:
    """Load one line. Returns the number of days that failed."""
    check_line_id(line_id)
    holidays = bank_holidays()
    strikes = seeds.strike_days(line_id)
    row = seeds.line_row(line_id)
    line = store.LineRow(
        line_name=row["line_name"],
        mode_name=row["mode_name"],
        refund_minutes=REFUND_MINUTES.get(row["mode_name"]),
    )
    patterns = compile_patterns(seeds.cause_patterns())
    stations, stops = read_reference(query, line_id)
    kept = store.replace_reference(
        conn, line_id, stations, stops, seeds.service_hours(line_id), line
    )
    _emit("late_reference", line=line_id, stations=kept, route_stops=len(stops))

    failures = 0
    planned = plan_days(today, days, store.loaded_days(conn, line_id), reload=reload)
    for day, data, read_seconds in read_days(query, line_id, planned, readers=readers):
        started = clock()
        try:
            if isinstance(data, Exception):
                raise data
            counts = store.load_day(
                conn,
                data,
                day_kind=day_kind(day, holidays),
                is_strike=day in strikes,
                source_commit=source_commit,
                patterns=patterns,
            )
        except Exception as exc:  # noqa: BLE001 - one bad day must not stop the others
            failures += 1
            _emit("late_load_failed", line=line_id, london_date=day, **_error(exc))
            continue
        _emit(
            "late_load_day",
            line=line_id,
            london_date=day,
            passes=counts.passes,
            status_intervals=counts.status_intervals,
            poll_gaps=counts.poll_gaps,
            bytes_scanned=data.bytes_scanned,
            # Reading and writing together, as before reads ran side by side.
            ms=round((read_seconds + clock() - started) * 1000),
            read_ms=round(read_seconds * 1000),
        )

    loaded = store.loaded_days(conn, line_id)
    store.refresh_calendar(conn, line_id, {d: day_kind(d, holidays) for d in loaded}, strikes)
    recaused = store.refresh_causes(conn, line_id, patterns)
    dropped = store.drop_before(conn, line_id, today - timedelta(days=store.KEEP_DAYS))
    if loaded and max(loaded).year > holidays_listed_through(holidays):
        _emit(
            "late_holidays_run_out",
            line=line_id,
            listed_through=holidays_listed_through(holidays),
        )
    _emit(
        "late_load_line",
        line=line_id,
        days_loaded=len(loaded),
        days_dropped=dropped,
        causes_changed=recaused,
    )
    return failures


def run(
    conn: store.Conn,
    query: Query,
    line_ids: Sequence[str],
    *,
    today: date,
    days: int,
    reload: bool,
    source_commit: str,
) -> int:
    """Migrate, then load each line. Returns the number of failures, lines and days together."""
    applied = store.migrate(conn)
    _emit("late_migrate", applied=applied)
    failures = 0
    for line_id in line_ids:
        try:
            failures += load_line(
                conn,
                query,
                line_id,
                today=today,
                days=days,
                reload=reload,
                source_commit=source_commit,
            )
        except Exception as exc:  # noqa: BLE001 - the next line still gets its turn
            failures += 1
            _emit("late_load_failed", line=line_id, **_error(exc))
    return failures
