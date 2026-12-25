"""The web service over a real store: every verdict and refusal, the page, headers and logs.

Requests go through httpx's ASGI transport: no socket, no server, and no
TestClient (which warns, and warnings fail the tests here).
"""

import asyncio
import json
import re
from collections.abc import Callable
from datetime import date

import httpx
import pytest
from fastapi import FastAPI

from mtd_late import page
from mtd_late.web import BRIEF, NO_STORE, SETTLED, UNAVAILABLE, create_app

from .helpers import (
    DECEMBER_WEEKDAYS,
    LINE,
    NOW,
    OXC,
    STD,
    Conn,
    mark_days,
    regular_day,
    seed_line,
)

ASKED = "2026-12-10T08:25"
# Words that would tell someone a refund is owed. Only TfL decides.
OWED = re.compile(
    r"\b(owed|entitled|eligible|guaranteed|you will get|you'll get|you can claim|claim your)\b",
    re.IGNORECASE,
)


def get(app: FastAPI, path: str, params: dict[str, str] | None = None) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://late.test") as client:
            return await client.get(path, params=params)

    return asyncio.run(send())


def trip(**changes: str) -> dict[str, str]:
    return {"line": LINE, "from": STD, "to": OXC, "at": ASKED, **changes}


@pytest.fixture
def app(conn: Conn, store_conninfo: str) -> FastAPI:
    """December's weekdays, with no train leaving STD at 08:30 or 08:40 on Thursday 10th."""
    seed_line(conn)
    for day in DECEMBER_WEEKDAYS:
        if day == date(2026, 12, 10):
            regular_day(conn, day, skip=lambda clock: clock.hour == 8 and 30 <= clock.minute <= 40)
        else:
            regular_day(conn, day)
    mark_days(conn, DECEMBER_WEEKDAYS)
    return create_app(store_conninfo, now=lambda: NOW)


def down() -> FastAPI:
    """An app whose database cannot be reached, retrying without waiting."""
    return create_app(
        "host=/nonexistent-socket-dir dbname=late user=nobody",
        now=lambda: NOW,
        retry_delay=0,
        sleep=lambda _: None,
    )


# ---- health and stations -----------------------------------------------------------


def test_health_says_the_last_day_loaded(app: FastAPI) -> None:
    response = get(app, "/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "last_day_loaded": {LINE: "2026-12-18"},
    }
    assert response.headers["cache-control"] == NO_STORE["Cache-Control"]


@pytest.mark.parametrize("make", [down, lambda: create_app(None)])
def test_health_is_503_when_the_database_cannot_be_reached(make: Callable[[], FastAPI]) -> None:
    response = get(make(), "/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unreachable"


def test_a_sleeping_database_is_tried_twice() -> None:
    waits: list[float] = []
    app = create_app(
        "host=/nonexistent-socket-dir dbname=late", retry_delay=0.5, sleep=waits.append
    )
    get(app, "/health")
    assert waits == [0.5]


def test_stations_are_listed_in_line_order(app: FastAPI) -> None:
    response = get(app, f"/lines/{LINE}/stations")
    assert response.status_code == 200
    stations = response.json()["stations"]
    assert [s["id"] for s in stations][:3] == ["EPP", "STD", "LST"]
    assert {s["id"] for s in stations if s["is_terminus"]} == {"EPP", "WRP", "BRE"}
    assert response.headers["cache-control"] == SETTLED["Cache-Control"]


def test_an_unknown_line_has_no_stations(app: FastAPI) -> None:
    response = get(app, "/lines/nope/stations")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "unknown_line"


# ---- trips: every verdict ------------------------------------------------------------


def test_a_late_trip(app: FastAPI) -> None:
    response = get(app, "/trips", trip())
    assert response.status_code == 200
    body = response.json()
    assert body["verdict"] == "late_15"
    assert (body["took_minutes"], body["usual_minutes"], body["late_minutes"]) == (45.0, 25.0, 20)
    assert body["compared_days"] == 13
    assert body["message"] == "Longer than usual by about 20 minutes."
    assert body["asked_at"] == "2026-12-10T08:25:00Z"
    assert body["arrived_at"] == "2026-12-10T09:10:00Z"
    assert body["data_to"] == "2026-12-18"
    assert response.headers["cache-control"] == SETTLED["Cache-Control"]


def test_a_trip_that_was_not_late(app: FastAPI) -> None:
    body = get(app, "/trips", trip(at="2026-12-10T07:25")).json()
    assert (body["verdict"], body["late_minutes"]) == ("not_late_15", 0)
    assert body["message"] == "Within 15 minutes of usual."


def test_no_train(conn: Conn, app: FastAPI) -> None:
    conn.execute("delete from pass where london_date = %s", (date(2026, 12, 10),))
    body = get(app, "/trips", trip()).json()
    assert body["verdict"] == "no_train"
    assert body["took_minutes"] is None


def test_not_known_is_an_answer_that_is_cached_briefly(app: FastAPI) -> None:
    response = get(app, "/trips", trip(at="2026-12-21T08:25"))
    assert response.status_code == 200
    body = response.json()
    assert (body["verdict"], body["reason"]) == ("not_known", "not_loaded")
    assert body["message"] == (
        "We have not loaded that day yet, so we cannot say. Data runs to 18 December 2026."
    )
    assert response.headers["cache-control"] == BRIEF["Cache-Control"]


# ---- trips: refusals -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "status", "code"),
    [
        (trip(line="nope"), 404, "unknown_line"),
        (trip(to="XXX"), 404, "unknown_station"),
        (trip(to=STD), 422, "same_station"),
        (trip(to="WRP"), 422, "end_of_line"),
        (trip(**{"from": "BNK", "to": "BRA"}), 422, "no_direct_train"),
        (trip(at="2026-12-26T08:25"), 422, "future"),
        (trip(at="2026-11-20T08:25"), 422, "too_old"),
        (trip(at="yesterday"), 422, "bad_time"),
        (trip(at="2026-03-29T01:30"), 422, "skipped_time"),
    ],
)
def test_refusals(app: FastAPI, params: dict[str, str], status: int, code: str) -> None:
    response = get(app, "/trips", params)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == BRIEF["Cache-Control"]


def test_the_repeated_hour_offers_both_readings(app: FastAPI) -> None:
    detail = get(app, "/trips", trip(at="2026-10-25T01:30")).json()["detail"]
    assert detail["code"] == "ambiguous_time"
    assert detail["readings"] == ["2026-10-25T01:30+01:00", "2026-10-25T01:30+00:00"]


def test_a_question_must_be_complete_and_short(app: FastAPI) -> None:
    assert get(app, "/trips", {"line": LINE, "from": STD}).status_code == 422
    assert get(app, "/trips", trip(to="X" * 41)).status_code == 422


def test_trips_are_503_when_the_database_cannot_be_reached() -> None:
    response = get(down(), "/trips", trip())
    assert response.status_code == 503
    assert response.json()["detail"]["message"] == UNAVAILABLE
    assert response.headers["cache-control"] == NO_STORE["Cache-Control"]


# ---- the page ----------------------------------------------------------------------------


def test_the_form_labels_every_field_and_leaves_out_the_ends_of_the_line(app: FastAPI) -> None:
    html = get(app, "/").text
    for field in ("line", "from", "to", "at"):
        assert f'<label for="{field}">' in html
        assert f'id="{field}"' in html
    assert '<option value="STD">Stratford</option>' in html
    assert 'value="EPP"' not in html
    assert "(Branch End, Epping, West Ruislip) are not covered yet" in html
    assert 'min="2026-11-27T12:00" max="2026-12-25T12:00"' in html


def test_a_late_answer_on_the_page_points_to_tfl(app: FastAPI) -> None:
    response = get(app, "/", trip())
    assert response.status_code == 200
    html = response.text
    assert "Late by 15 minutes or more" in html
    assert "about 20 minutes longer than usual" in html
    assert page.REFUND_NOTE in html
    assert f'href="{page.REFUNDS_URL}"' in html
    assert response.headers["cache-control"] == SETTLED["Cache-Control"]


def test_only_a_late_answer_mentions_refunds(conn: Conn, app: FastAPI) -> None:
    assert "refund" not in get(app, "/", trip(at="2026-12-10T07:25")).text.lower()
    assert "refund" not in get(app, "/", trip(at="2026-12-21T08:25")).text.lower()
    conn.execute("delete from pass where london_date = %s", (date(2026, 12, 10),))
    assert "refund" not in get(app, "/", trip()).text.lower()


def test_a_strike_day_says_strikes_are_not_refunded(conn: Conn, app: FastAPI) -> None:
    conn.execute("update load_run set is_strike = true where london_date = '2026-12-10'")
    html = get(app, "/", trip()).text
    assert "This was a strike day. TfL does not refund delays caused by strikes." in html


@pytest.mark.parametrize(
    "params",
    [
        trip(),
        trip(at="2026-12-10T07:25"),
        trip(at="2026-12-21T08:25"),
        trip(at="2026-12-10T03:00"),
        trip(to="WRP"),
        trip(at="2026-10-25T01:30"),
    ],
)
def test_no_answer_says_a_refund_is_owed(app: FastAPI, params: dict[str, str]) -> None:
    for path in ("/", "/trips"):
        text = get(app, path, params).text
        assert OWED.search(text) is None, OWED.search(text)


def test_every_page_credits_tfl_and_runs_no_script(app: FastAPI) -> None:
    for params in (None, trip(), trip(to="WRP")):
        html = get(app, "/", params).text
        assert "Powered by TfL Open Data. Not affiliated with Transport for London." in html
        assert "<script" not in html
        assert "<img" not in html


def test_the_repeated_hour_on_the_page_links_both_readings(app: FastAPI) -> None:
    response = get(app, "/", trip(at="2026-10-25T01:30"))
    assert response.status_code == 422
    html = response.text
    assert "01:30 British Summer Time" in html
    assert "01:30 Greenwich Mean Time" in html
    assert "at=2026-10-25T01%3A30%2B01%3A00" in html


def test_half_a_question_asks_for_the_rest(app: FastAPI) -> None:
    html = get(app, "/", {"line": LINE, "from": STD}).text
    assert "Pick both stations and a time." in html


def test_the_page_says_when_the_database_is_down() -> None:
    response = get(down(), "/", trip())
    assert response.status_code == 503
    assert UNAVAILABLE in response.text
    assert response.headers["cache-control"] == NO_STORE["Cache-Control"]


def test_the_style_sheet() -> None:
    response = get(create_app(None), "/style.css")
    assert response.headers["content-type"].startswith("text/css")
    assert response.text == page.STYLE


# ---- headers and logs ------------------------------------------------------------------


def test_every_response_carries_the_security_headers(app: FastAPI) -> None:
    for path, params in (("/", None), ("/trips", trip()), ("/health", None), ("/nowhere", None)):
        headers = get(app, path, params).headers
        assert "default-src 'none'" in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "no-referrer"


def test_the_log_holds_neither_the_question_nor_the_address(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("INFO", logger="mtd_late.web"):
        get(app, "/trips", trip())
    lines = [r.message for r in caplog.records if r.name == "mtd_late.web"]
    assert len(lines) == 1
    logged = json.loads(lines[0])
    assert logged["route"] == "/trips"
    assert (logged["status"], logged["verdict"]) == (200, "late_15")
    for secret in ("127.0.0.1", STD, OXC, "08:25", "2026-12-10"):
        assert secret not in lines[0]
