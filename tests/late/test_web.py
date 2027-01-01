"""The web service over a real store: every verdict and refusal, the page, headers and logs.

Requests go through httpx's ASGI transport: no socket, no server, and no
TestClient (which warns, and warnings fail the tests here).
"""

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from html import unescape

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from mtd_late import page
from mtd_late.causes import SHOW_REFUND_OUTLOOK
from mtd_late.lines import CHECKER_LINES, SHOWN_LINES
from mtd_late.lookup import Answer, StationInfo, decide
from mtd_late.web import (
    BRIEF,
    NO_STORE,
    SETTLED,
    UNAVAILABLE,
    Database,
    Unavailable,
    create_app,
    refund_outlook_shown,
)

from .helpers import (
    DECEMBER_WEEKDAYS,
    LINE,
    NOW,
    OWED,
    OXC,
    STD,
    Conn,
    at,
    mark_days,
    regular_day,
    seed_line,
)

ASKED = "2026-12-10T08:25"


def get(app: FastAPI, path: str, params: dict[str, str] | None = None) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://late.test") as client:
            return await client.get(path, params=params)

    return asyncio.run(send())


def trip(**changes: str) -> dict[str, str]:
    return {"line": LINE, "from": STD, "to": OXC, "at": ASKED, **changes}


@pytest.fixture
def app(conn: Conn, reader_conninfo: str) -> FastAPI:
    """December's weekdays, with no train leaving STD at 08:30 or 08:40 on Thursday 10th."""
    seed_line(conn)
    for day in DECEMBER_WEEKDAYS:
        if day == date(2026, 12, 10):
            regular_day(conn, day, skip=lambda clock: clock.hour == 8 and 30 <= clock.minute <= 40)
        else:
            regular_day(conn, day)
    mark_days(conn, DECEMBER_WEEKDAYS)
    # Most tests here cover the refund outlook; the live default, off, has its own below.
    return create_app(reader_conninfo, now=lambda: NOW, outlook=True)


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
    conn.execute("delete from station_day where london_date = %s", (date(2026, 12, 10),))
    body = get(app, "/trips", trip()).json()
    assert body["verdict"] == "no_train"
    assert body["took_minutes"] is None


def test_a_christmas_question_says_why_it_cannot_be_judged(conn: Conn, app: FastAPI) -> None:
    mark_days(conn, [date(2026, 12, 24)])
    body = get(app, "/trips", trip(at="2026-12-24T18:00")).json()
    assert (body["verdict"], body["reason"]) == ("not_known", "special_timetable")
    assert body["message"] == (
        "TfL runs a special timetable over Christmas and New Year, so there is no "
        "usual time to compare with and we cannot say."
    )
    html = get(app, "/", trip(at="2026-12-24T18:00")).text
    assert "special timetable over Christmas and New Year" in html
    assert "refund" not in html.lower()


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
    assert "Longer than usual by 15 minutes or more" in html
    assert "about 20 minutes longer than usual" in html
    assert "Refund from TfL?" in html
    # No status recorded in this store, so there is no reason to read.
    assert "Hard to say" in html
    assert page.REFUND_HOW in html
    assert f'href="{page.REFUNDS_URL}"' in html
    assert response.headers["cache-control"] == SETTLED["Cache-Control"]


def test_only_a_late_answer_mentions_refunds(conn: Conn, app: FastAPI) -> None:
    assert "refund" not in get(app, "/", trip(at="2026-12-10T07:25")).text.lower()
    assert "refund" not in get(app, "/", trip(at="2026-12-21T08:25")).text.lower()
    conn.execute("delete from station_day where london_date = %s", (date(2026, 12, 10),))
    assert "refund" not in get(app, "/", trip()).text.lower()


def test_a_strike_day_says_strikes_are_not_refunded(conn: Conn, app: FastAPI) -> None:
    conn.execute("update load_run set is_strike = true where london_date = '2026-12-10'")
    html = get(app, "/", trip()).text
    said = unescape(html)
    assert (
        "A strike was called for this day, and TfL doesn't refund delays caused by strikes." in said
    )
    assert "Unlikely" in html
    # The refund block says it once; the page's own strike note is for answers without one.
    assert html.count("strike was called") == 1


def test_a_strike_day_without_a_late_trip_keeps_the_page_note(conn: Conn, app: FastAPI) -> None:
    conn.execute("update load_run set is_strike = true where london_date = '2026-12-10'")
    html = get(app, "/", trip(at="2026-12-10T07:25")).text
    assert "A strike was called for this day. TfL does not refund delays caused by strikes." in html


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


def test_the_answer_is_said_in_a_word_and_sets_the_page_tone(app: FastAPI) -> None:
    late = get(app, "/", trip()).text
    assert '<body class="v-late_15">' in late
    assert f'<p class="question">{page.QUESTION}</p>' in late
    assert '<p class="word">Yes</p>' in late
    calm = get(app, "/", trip(at="2026-12-10T07:25")).text
    assert '<p class="word">No</p>' in calm
    assert '<body class="v-not_late_15">' in calm
    assert "Check another trip" in calm


def test_the_page_needs_no_inline_style(app: FastAPI) -> None:
    # The policy allows styles only from the service itself, so a style
    # attribute would be ignored by the browser.
    response = get(app, "/", trip())
    assert "style-src 'self'" in response.headers["content-security-policy"]
    assert "style=" not in response.text
    for n in (0, 49, 82, 91, 100):
        assert f".w{n} {{ width: {n}%; }}" in page.STYLE
        assert f".at{n} {{ left: {n}%; }}" in page.STYLE


def test_an_answer_without_a_comparison_shows_no_figures(app: FastAPI) -> None:
    html = get(app, "/", trip(at="2026-12-06T12:00")).text
    assert 'class="stats"' not in html
    assert '<p class="word">' in html


def test_one_minute_is_singular() -> None:
    assert page._minutes(1) == "1 minute"
    assert page._minutes(2) == "2 minutes"


def test_every_verdict_has_a_word() -> None:
    assert set(page.WORDS) == set(page.HEADINGS)


def test_the_figures_add_up_and_mark_15_minutes_over_usual() -> None:
    figures = page._figures(41, 22, 19)
    assert "<strong>41 min</strong>" in figures
    assert "<strong>22 min</strong>" in figures
    assert "<strong>+19 min</strong>" in figures
    # 22 + 15 = 37 on a scale of 41 x 1.1 = 45.1: 82%; took 41 is 91%, usual 22 is 49%.
    assert 'class="mark at82"' in figures
    assert 'class="fill w91"' in figures
    assert 'class="fill w49"' in figures
    assert "<strong>&#8722;3 min</strong>" in page._figures(20, 23, -3)


def test_an_empty_store_says_nothing_is_loaded_yet() -> None:
    html = page.render(now=NOW)
    assert page.NOTHING_LOADED in html
    assert "<form" not in html


def test_before_the_first_load_the_page_and_health_answer(conn: Conn, reader_conninfo: str) -> None:
    empty = create_app(reader_conninfo, now=lambda: NOW)
    response = get(empty, "/")
    assert response.status_code == 200
    assert page.NOTHING_LOADED in response.text
    assert response.headers["cache-control"] == NO_STORE["Cache-Control"]
    health = get(empty, "/health")
    assert health.json() == {"status": "ok", "database": "ok", "last_day_loaded": {}}


def test_a_question_before_the_first_load_gets_an_answer_not_the_notice(
    conn: Conn, reader_conninfo: str
) -> None:
    response = get(create_app(reader_conninfo, now=lambda: NOW), "/", trip())
    assert page.NOTHING_LOADED not in response.text


def test_a_down_database_is_not_reported_as_an_empty_store() -> None:
    html = get(down(), "/", trip()).text
    assert page.NOTHING_LOADED not in html


def test_a_loaded_store_shows_the_form_not_the_notice(app: FastAPI) -> None:
    html = get(app, "/").text
    assert "<form" in html
    assert page.NOTHING_LOADED not in html


def test_the_style_sheet() -> None:
    response = get(create_app(None), "/style.css")
    assert response.headers["content-type"].startswith("text/css")
    assert response.text == page.STYLE


def test_the_page_names_its_style_sheet_by_its_content() -> None:
    html = get(create_app(None), "/").text
    assert f'href="/style.css?v={page.STYLE_VERSION}"' in html
    assert page.STYLE_VERSION == hashlib.sha256(page.STYLE.encode()).hexdigest()[:12]
    versioned = get(create_app(None), page.STYLE_HREF)
    assert versioned.text == page.STYLE


def test_the_page_carries_a_share_preview(app: FastAPI) -> None:
    html = get(app, "/").text
    assert f'<meta property="og:title" content="{page.TITLE}">' in html
    assert f'<meta property="og:image" content="{page.SITE_URL}{page.SHARE_IMAGE_HREF}">' in html
    assert '<meta name="twitter:card" content="summary_large_image">' in html
    assert f'<meta name="description" content="{page._e(page.DESCRIPTION)}">' in html
    # og:url would point a shared answer's preview at the front page.
    assert "og:url" not in html


def test_an_outage_never_previews_a_verdict() -> None:
    html = get(down(), "/", trip()).text
    assert f'<meta property="og:description" content="{page._e(page.DESCRIPTION)}">' in html


def test_a_shared_answer_previews_its_verdict(app: FastAPI) -> None:
    late = get(app, "/", trip()).text
    assert (
        '<meta property="og:description" content="Yes. Stratford to Oxford Circus on the Central line at 08:25 on '
        "Thursday 10 December: longer than usual by 15 minutes or more "
        '(took 45 minutes, usually 25 minutes).">'
    ) in late
    calm = get(app, "/", trip(at="2026-12-10T07:25")).text
    assert (
        'content="No. Stratford to Oxford Circus on the Central line at 07:25 on Thursday 10 December'
        in calm
    )
    # Not known, and a refused question, say what the page does, not a verdict.
    for params in (trip(at="2026-12-06T12:00"), trip(to="940GZZLUNOPE")):
        html = get(app, "/", params).text
        assert f'<meta name="description" content="{page._e(page.DESCRIPTION)}">' in html


def test_the_preview_escapes_station_names_once() -> None:
    bush = StationInfo("940GZZLUSBC", "Shepherd's Bush (Central)", False, 0)
    lvt = StationInfo("940GZZLULVT", "Liverpool Street", False, 0)
    asked = datetime(2026, 12, 9, 10, 2, tzinfo=UTC)
    common = {
        "line_id": "central",
        "from_station": bush,
        "to_station": lvt,
        "asked_at": asked,
        "compared_days": 24,
        "tfl_said": (),
        "day_kind": "weekday",
        "data_to": date(2026, 12, 25),
    }
    late = Answer(
        verdict="late_15",
        took=timedelta(minutes=65, seconds=18),
        usual=timedelta(minutes=24),
        late_minutes=41,
        arrived_at=asked + timedelta(minutes=65, seconds=18),
        **common,  # type: ignore[arg-type]
    )
    html = page.render(now=NOW, result=late)
    assert (
        'content="Yes. Shepherd&#x27;s Bush (Central) to Liverpool Street at 10:02 on '
        "Wednesday 9 December: longer than usual by 15 minutes or more "
        '(took 65 minutes, usually 24 minutes)."'
    ) in html
    no_train = Answer(
        verdict="no_train",
        **common,  # type: ignore[arg-type]
    )
    assert f'content="{page._e(page.DESCRIPTION)}"' in page.render(now=NOW, result=no_train)


def test_the_page_and_picture_answer_head_requests() -> None:
    async def head(path: str) -> int:
        transport = httpx.ASGITransport(app=create_app(None))
        async with httpx.AsyncClient(transport=transport, base_url="http://late.test") as client:
            return (await client.head(path)).status_code

    assert asyncio.run(head(page.SHARE_IMAGE)) == 200
    assert asyncio.run(head("/")) == 503


def test_the_share_image_is_a_1200_by_630_png() -> None:
    response = get(create_app(None), page.SHARE_IMAGE)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    body = response.content
    assert body[:8] == b"\x89PNG\r\n\x1a\n"
    assert (int.from_bytes(body[16:20]), int.from_bytes(body[20:24])) == (1200, 630)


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


# ---- the database user and its transactions -----------------------------------------


def test_the_host_checks_liveness_without_the_database() -> None:
    response = get(down(), "/live")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_health_refuses_a_database_user_that_can_write(conn: Conn, store_conninfo: str) -> None:
    # The tests' own user is a superuser: exactly what the service must not run as.
    response = get(create_app(store_conninfo, now=lambda: NOW), "/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unsafe"


def test_every_read_is_a_read_only_transaction(store_conninfo: str) -> None:
    # Even a user that could write cannot, inside the service's transactions.
    with pytest.raises(Unavailable) as caught, Database(store_conninfo).reading() as conn:
        conn.execute("delete from load_run")
    assert isinstance(caught.value.__cause__, psycopg.errors.ReadOnlySqlTransaction)


def test_a_slow_statement_is_stopped_at_two_seconds(reader_conninfo: str) -> None:
    started = time.perf_counter()
    with pytest.raises(Unavailable) as caught, Database(reader_conninfo).reading() as conn:
        conn.execute("select pg_sleep(3)")
    assert isinstance(caught.value.__cause__, psycopg.errors.QueryCanceled)
    assert time.perf_counter() - started < 3


def test_a_malformed_address_is_unavailable_not_an_error() -> None:
    app = create_app("not a connection string", retry_delay=0, sleep=lambda _: None)
    assert get(app, "/health").status_code == 503


# ---- what the page shows -------------------------------------------------------------


def test_what_is_asked_comes_back_escaped(app: FastAPI) -> None:
    html = get(app, "/", trip(at='"><script>alert(1)</script>')).text
    assert "<script" not in html
    assert 'value="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"' in html


STATIONS = (StationInfo(STD, "Stratford", False, 2), StationInfo(OXC, "Oxford Circus", False, 5))


def rendered(took: timedelta, usual: timedelta) -> str:
    asked = datetime(2026, 12, 10, 8, 25, tzinfo=UTC)
    verdict, _, _, late = decide(took, [usual] * 5)
    result = Answer(
        line_id=LINE,
        from_station=STATIONS[0],
        to_station=STATIONS[1],
        asked_at=asked,
        verdict=verdict,
        took=took,
        usual=usual,
        compared_days=5,
        late_minutes=late,
        arrived_at=asked + took,
        day_kind="weekday",
        data_to=date(2026, 12, 18),
    )
    return page.render(now=NOW, result=result)


def test_the_minutes_shown_add_up_to_the_verdict() -> None:
    # 40 min 36 s against 25 min 48 s: 14 min 48 s longer, so 14 whole minutes.
    html = rendered(timedelta(minutes=40, seconds=36), timedelta(minutes=25, seconds=48))
    assert "got there at 09:05, 40 minutes after the time you gave" in html
    assert "usually takes about 26 minutes" in html
    assert "about 14 minutes longer than usual, within 15 minutes of usual" in html
    # Against 25 min 24 s it is 15 min 12 s longer: 15 whole minutes, late.
    html = rendered(timedelta(minutes=40, seconds=36), timedelta(minutes=25, seconds=24))
    assert "usually takes about 25 minutes" in html
    assert "about 15 minutes longer than usual" in html
    assert "Longer than usual by 15 minutes or more" in html


def test_a_repeated_hour_reading_names_its_zone(conn: Conn, app: FastAPI) -> None:
    html = get(app, "/", trip(at="2026-12-10T08:25+00:00")).text
    # An offset that is not ambiguous needs no zone, and the field shows London time.
    assert "at 08:25 on Thursday 10 December" in html
    assert 'value="2026-12-10T08:25"' in html
    asked = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)  # 01:30 BST, the first of two
    result = Answer(
        line_id=LINE,
        from_station=STATIONS[0],
        to_station=STATIONS[1],
        asked_at=asked,
        verdict="not_known",
        reason="not_loaded",
    )
    assert "at 01:30 British Summer Time on Sunday 25 October" in page.render(
        now=NOW, result=result
    )


# ---- every line ------------------------------------------------------------------


def add_second_line(conn: Conn) -> None:
    conn.execute(
        "insert into line (line_id, line_name, mode_name, refund_minutes)"
        " values ('hammersmith-city', 'Hammersmith & City', 'tube', 15)"
    )
    conn.execute(
        "insert into station (line_id, station_id, station_name, is_terminus, line_order)"
        " values ('hammersmith-city', 'HSC1', 'Aldgate East', false, 1),"
        " ('hammersmith-city', 'HSC2', 'Whitechapel', false, 2)"
    )
    conn.execute(
        "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
        " status_intervals, poll_gaps, source_commit)"
        " values ('hammersmith-city', '2026-12-10', 'weekday', false, 0, 0, 0, 'test')"
    )


BOTH = frozenset({"central", "hammersmith-city"})


def both_lines(conn: Conn, reader_conninfo: str) -> FastAPI:
    """The app with a second line loaded and shown. Central comes from the app fixture."""
    add_second_line(conn)
    return create_app(reader_conninfo, now=lambda: NOW, shown=BOTH)


def test_lines_are_listed_by_name(conn: Conn, app: FastAPI, reader_conninfo: str) -> None:
    response = get(both_lines(conn, reader_conninfo), "/lines")
    assert response.status_code == 200
    assert response.json() == {
        "lines": [
            {"id": "central", "name": "Central", "label": "Central line", "refund_minutes": 15},
            {
                "id": "hammersmith-city",
                "name": "Hammersmith & City",
                "label": "Hammersmith & City line",
                "refund_minutes": 15,
            },
        ]
    }


def test_a_loaded_line_not_yet_shown_stays_hidden(conn: Conn, app: FastAPI) -> None:
    add_second_line(conn)
    assert [line["id"] for line in get(app, "/lines").json()["lines"]] == ["central"]
    assert get(app, "/lines/hammersmith-city/stations").status_code == 404
    trip_there = {"line": "hammersmith-city", "from": "HSC1", "to": "HSC2", "at": ASKED}
    assert get(app, "/trips", trip_there).json()["detail"]["code"] == "unknown_line"
    assert "Hammersmith" not in get(app, "/").text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, set(SHOWN_LINES)),
        ("", set(SHOWN_LINES)),
        ("central, jubilee ,", {"central", "jubilee"}),
    ],
)
def test_the_shown_lines_come_from_the_environment(value: str | None, expected: set[str]) -> None:
    from mtd_late.web import shown_lines

    assert shown_lines({} if value is None else {"LATE_SHOWN_LINES": value}) == expected


def test_with_one_line_the_form_has_no_line_picker(app: FastAPI) -> None:
    html = get(app, "/").text
    assert "Show stations" not in html
    assert '<option value="central" selected>Central</option>' in html


def test_with_two_lines_the_line_is_picked_first(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    html = get(both_lines(conn, reader_conninfo), "/", {"line": "hammersmith-city"}).text
    assert "Show stations" in html
    assert '<option value="hammersmith-city" selected>Hammersmith &amp; City</option>' in html
    # The trip form carries the line its stations were drawn for.
    assert '<input type="hidden" name="line" value="hammersmith-city">' in html
    assert "Stations on the Hammersmith &amp; City line." in html
    assert "Aldgate East" in html and "Oxford Circus" not in html


def test_the_page_opens_on_the_central_line_not_the_first_by_name(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    conn.execute(
        "insert into line (line_id, line_name, mode_name, refund_minutes)"
        " values ('bakerloo', 'Bakerloo', 'tube', 15)"
    )
    conn.execute(
        "insert into station (line_id, station_id, station_name, is_terminus, line_order)"
        " values ('bakerloo', 'BAK1', 'Kenton', false, 1), ('bakerloo', 'BAK2', 'Baker Street', false, 2)"
    )
    conn.execute(
        "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
        " status_intervals, poll_gaps, source_commit)"
        " values ('bakerloo', '2026-12-10', 'weekday', false, 0, 0, 0, 'test')"
    )
    both = create_app(reader_conninfo, now=lambda: NOW, shown={"central", "bakerloo"})
    html = get(both, "/").text
    assert '<option value="central" selected>Central</option>' in html
    assert '<input type="hidden" name="line" value="central">' in html


def test_an_unknown_line_on_the_page_falls_back_to_the_first(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    html = get(both_lines(conn, reader_conninfo), "/", {"line": "nowhere"}).text
    assert '<input type="hidden" name="line" value="central">' in html


def test_the_api_gives_the_cause_and_the_refund_outlook(conn: Conn, app: FastAPI) -> None:
    conn.execute(
        "insert into status (line_id, starts_at, ends_at, is_missing, severity_description,"
        " reason, is_planned, cause) values (%s, %s, %s, false, 'Severe Delays',"
        " 'Severe delays while we fix a signal failure.', false, 'Signal failures')",
        (LINE, at(date(2026, 12, 10), "08:00"), at(date(2026, 12, 10), "10:00")),
    )
    body = get(app, "/trips", trip()).json()
    assert body["verdict"] == "late_15"
    assert body["line_name"] == "Central line"
    assert body["tfl_said"][0]["cause"] == "Signal failures"
    assert body["refund"]["outlook"] == "likely"
    assert body["refund"]["refund_minutes"] == 15
    html = get(app, "/", trip()).text
    assert '<div class="refund likely">' in html
    assert '<p class="outlook">Likely</p>' in html


@pytest.mark.parametrize(
    ("cause", "outlook"),
    [
        ("Signal failures", "likely"),
        ("Customer incidents and illness", "unlikely"),
        ("Train cancellations", "unclear"),
    ],
)
def test_no_refund_outlook_on_the_page_says_a_refund_is_owed(
    conn: Conn, app: FastAPI, cause: str, outlook: str
) -> None:
    conn.execute(
        "insert into status (line_id, starts_at, ends_at, is_missing, severity_description,"
        " reason, is_planned, cause) values (%s, %s, %s, false, 'Severe Delays', 'Delays.',"
        " false, %s)",
        (LINE, at(date(2026, 12, 10), "08:00"), at(date(2026, 12, 10), "10:00"), cause),
    )
    for path in ("/", "/trips"):
        text = get(app, path, trip()).text
        assert OWED.search(text) is None, OWED.search(text)
    assert get(app, "/trips", trip()).json()["refund"]["outlook"] == outlook


def test_a_trip_within_fifteen_minutes_has_no_refund_in_the_api(app: FastAPI) -> None:
    assert get(app, "/trips", trip(at="2026-12-10T07:25")).json()["refund"] is None


# ---- the outlook switched off, as it is until ADR-023 is accepted -----------------------


def test_the_outlook_is_off_unless_switched_on() -> None:
    assert SHOW_REFUND_OUTLOOK is False
    assert refund_outlook_shown({}) is False
    assert refund_outlook_shown({"LATE_REFUND_OUTLOOK": "1"}) is True
    assert refund_outlook_shown({"LATE_REFUND_OUTLOOK": " TRUE "}) is True
    assert refund_outlook_shown({"LATE_REFUND_OUTLOOK": "0"}) is False


def test_with_the_outlook_off_a_late_answer_keeps_d81s_refund_note(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    conn.execute(
        "insert into status (line_id, starts_at, ends_at, is_missing, severity_description,"
        " reason, is_planned, cause) values (%s, %s, %s, false, 'Severe Delays',"
        " 'Severe delays while we fix a signal failure.', false, 'Signal failures')",
        (LINE, at(date(2026, 12, 10), "08:00"), at(date(2026, 12, 10), "10:00")),
    )
    plain = create_app(reader_conninfo, now=lambda: NOW)
    body = get(plain, "/trips", trip()).json()
    assert body["verdict"] == "late_15"
    assert "refund" not in body
    assert body["tfl_said"][0]["reason"] == "Severe delays while we fix a signal failure."
    assert "cause" not in body["tfl_said"][0]
    html = get(plain, "/", trip()).text
    assert page.REFUND_NOTE in html
    assert f'href="{page.REFUNDS_URL}"' in html
    assert "Refund from TfL?" not in html
    assert 'class="refund' not in html


def test_with_the_outlook_off_a_strike_day_keeps_both_notes(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    conn.execute("update load_run set is_strike = true where london_date = '2026-12-10'")
    html = get(create_app(reader_conninfo, now=lambda: NOW), "/", trip()).text
    assert "A strike was called for this day. TfL does not refund delays caused by strikes." in html
    assert page.REFUND_NOTE in html


# ---- the four lines that passed their incident check (ADR-023) ----------------------

FOUR = ("bakerloo", "jubilee", "northern", "victoria")
NAMES_OF = {
    "bakerloo": "Bakerloo",
    "jubilee": "Jubilee",
    "northern": "Northern",
    "victoria": "Victoria",
    "piccadilly": "Piccadilly",
}


def add_line(conn: Conn, line_id: str, *, loaded: bool = True) -> None:
    """A small line with two stations, and (unless `loaded` is false) one loaded day."""
    conn.execute(
        "insert into line (line_id, line_name, mode_name, refund_minutes)"
        " values (%s, %s, 'tube', 15)",
        (line_id, NAMES_OF[line_id]),
    )
    conn.execute(
        "insert into station (line_id, station_id, station_name, is_terminus, line_order)"
        " values (%s, %s, %s, false, 1), (%s, %s, %s, false, 2)",
        (
            line_id,
            f"{line_id}-1",
            f"{NAMES_OF[line_id]} one",
            line_id,
            f"{line_id}-2",
            f"{NAMES_OF[line_id]} two",
        ),
    )
    if loaded:
        conn.execute(
            "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
            " status_intervals, poll_gaps, source_commit)"
            " values (%s, '2026-12-10', 'weekday', false, 0, 0, 0, 'test')",
            (line_id,),
        )


def test_every_shown_line_is_loaded_and_the_piccadilly_is_not_shown() -> None:
    assert set(SHOWN_LINES) <= set(CHECKER_LINES)
    assert SHOWN_LINES == ("central", *FOUR)
    # Loaded in the same order the page opens on, the Central first.
    assert list(SHOWN_LINES) == [line for line in CHECKER_LINES if line in SHOWN_LINES]
    assert "piccadilly" in CHECKER_LINES
    assert "piccadilly" not in SHOWN_LINES


def five_lines(conn: Conn, reader_conninfo: str) -> FastAPI:
    for line_id in (*FOUR, "piccadilly"):
        add_line(conn, line_id)
    return create_app(reader_conninfo, now=lambda: NOW, outlook=True)


def test_the_api_lists_the_five_shown_lines_and_not_the_piccadilly(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    five = five_lines(conn, reader_conninfo)
    found = get(five, "/lines").json()["lines"]
    assert [line["id"] for line in found] == [
        "bakerloo",
        "central",
        "jubilee",
        "northern",
        "victoria",
    ]
    assert get(five, "/lines/piccadilly/stations").status_code == 404
    assert get(five, "/lines/northern/stations").status_code == 200


def test_the_page_offers_five_lines_and_opens_on_the_central(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    html = get(five_lines(conn, reader_conninfo), "/").text
    for name in ("Bakerloo", "Central", "Jubilee", "Northern", "Victoria"):
        assert f">{name}</option>" in html
    assert "Piccadilly" not in html
    assert '<option value="central" selected>Central</option>' in html
    assert '<input type="hidden" name="line" value="central">' in html
    assert page.LEAD_WITH_LINES in html
    assert "Stations on the Central line." in html
    assert "Show stations" in html
    assert "<script" not in html


def test_choosing_another_line_leads_to_that_lines_stations(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    html = get(five_lines(conn, reader_conninfo), "/", {"line": "victoria"}).text
    assert '<option value="victoria" selected>Victoria</option>' in html
    assert '<input type="hidden" name="line" value="victoria">' in html
    assert "Stations on the Victoria line." in html
    assert "Victoria one" in html and "Stratford" not in html


def test_the_picker_form_is_a_get_that_sends_only_the_line(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    html = get(five_lines(conn, reader_conninfo), "/").text
    picker = html.split('<form class="lines"', 1)[1].split("</form>", 1)[0]
    assert 'method="get" action="/"' in picker
    assert 'name="line"' in picker
    assert 'name="from"' not in picker and 'name="at"' not in picker


def test_an_answer_names_the_line_it_is_about(app: FastAPI) -> None:
    html = get(app, "/", trip()).text
    assert "Stratford to Oxford Circus on the Central line at 08:25" in unescape(html)


def test_a_piccadilly_question_is_refused_on_the_page_and_in_the_api(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    five = five_lines(conn, reader_conninfo)
    asked = {"line": "piccadilly", "from": "piccadilly-1", "to": "piccadilly-2", "at": ASKED}
    assert get(five, "/trips", asked).json()["detail"]["code"] == "unknown_line"
    response = get(five, "/", asked)
    assert response.status_code == 404
    assert "does not cover that line" in response.text
    assert "Piccadilly" not in response.text.replace("does not cover", "")


def test_a_shown_line_with_no_day_loaded_yet_is_not_shown(
    conn: Conn, app: FastAPI, reader_conninfo: str
) -> None:
    """Between merging the six-line load and its first night, the line's rows may exist
    (its stations are written first) but no day is in: it must answer nowhere."""
    add_line(conn, "bakerloo", loaded=False)
    waiting = create_app(reader_conninfo, now=lambda: NOW, outlook=True)
    assert [line["id"] for line in get(waiting, "/lines").json()["lines"]] == ["central"]
    assert get(waiting, "/lines/bakerloo/stations").status_code == 404
    asked = {"line": "bakerloo", "from": "bakerloo-1", "to": "bakerloo-2", "at": ASKED}
    refused = get(waiting, "/trips", asked)
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "unknown_line"
    html = get(waiting, "/").text
    assert "Bakerloo" not in html
    # Only the Central is loaded, so the page has no picker yet.
    assert "Show stations" not in html
    asked_on_page = get(waiting, "/", asked)
    assert asked_on_page.status_code == 404
    assert "Bakerloo one" not in asked_on_page.text
    # Once its first day is in, the line joins.
    conn.execute(
        "insert into load_run (line_id, london_date, day_kind, is_strike, passes,"
        " status_intervals, poll_gaps, source_commit)"
        " values ('bakerloo', '2026-12-10', 'weekday', false, 0, 0, 0, 'test')"
    )
    assert get(waiting, "/lines/bakerloo/stations").status_code == 200
    assert [line["id"] for line in get(waiting, "/lines").json()["lines"]] == [
        "bakerloo",
        "central",
    ]
