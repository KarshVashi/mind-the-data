"""The review desk API on real Postgres: the queue, answers, history and the local-only guard."""

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from mtd_review import __main__ as entry
from mtd_review import app as desk
from mtd_review.app import PAGE

from .helpers import Conn, key

BASE = "http://127.0.0.1:8765"
LOCAL = {"Origin": BASE}
JUDGE = "rule@000000000000"
# text: (the judge's answer, sampled?)
TEXTS = {
    "minor delays due to a signal failure at baker street": ("Signal failures", True),
    "severe delays due to an earlier signal failure": ("Signal failures", True),
    "minor delays due to a faulty train at euston": ("Faulty trains", True),
    "no service while we fix a gas leak": ("No cause given", True),
    "part suspended due to damage to the track": ("No cause given", False),
    "minor delays while we respond to an incident": ("No cause given", False),
}
SAMPLED = [text for text, (_, is_sampled) in TEXTS.items() if is_sampled]
FIRST = SAMPLED[0]


@pytest.fixture
def app(conn: Conn, conninfo: str) -> Iterator[FastAPI]:
    for minutes, (text, (cause, is_sampled)) in enumerate(TEXTS.items(), start=10):
        group = sum(1 for c, _ in TEXTS.values() if c == cause)
        conn.execute(
            "insert into reason (reason_text, line_ids, minutes, first_seen, last_seen,"
            " sample_cause, sample_of) values (%s, 'bakerloo', %s, '2026-11-04', '2026-11-14',"
            " %s, %s)",
            (text, minutes, cause if is_sampled else None, group if is_sampled else None),
        )
        conn.execute(
            "insert into prediction (judge, reason_key, cause) values (%s, md5(%s), %s)",
            (JUDGE, text, cause),
        )
    yield desk.create_app(conninfo, judge=JUDGE)


async def _send(app: FastAPI, requests: list[tuple[str, str, dict[str, Any]]]) -> list[Any]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        return await asyncio.gather(
            *(client.request(method, url, **kwargs) for method, url, kwargs in requests)
        )


def call(app: FastAPI, method: str, url: str, **kwargs: Any) -> httpx.Response:
    response: httpx.Response = asyncio.run(_send(app, [(method, url, kwargs)]))[0]
    return response


def decide(app: FastAPI, text: str, cause: str, **fields: Any) -> httpx.Response:
    body = {"decision_id": str(uuid.uuid4()), "decision_pass": 1, "cause": cause} | fields
    return call(app, "POST", f"/reasons/{key(text)}/decisions", json=body, headers=LOCAL)


def no_database_text(response: httpx.Response) -> bool:
    return not any(word in response.text for word in ("constraint", "violates", "decision_one"))


def queue(app: FastAPI, **params: Any) -> httpx.Response:
    return call(app, "GET", "/queue", params={"set": "sample", "pass": 1, "limit": 50, **params})


def test_health(app: FastAPI) -> None:
    response = call(app, "GET", "/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_the_queue_never_holds_the_rules_answer(app: FastAPI) -> None:
    response = queue(app)
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == len(SAMPLED)
    for item in items:
        assert set(item) == {"reason_key", "reason_text", "line_ids", "minutes"}
    causes = {cause for cause, _ in TEXTS.values()}
    assert not any(cause in response.text for cause in causes)


def test_the_sample_comes_in_md5_order_without_answered_texts(app: FastAPI) -> None:
    assert decide(app, FIRST, "Signal failures").status_code == 201
    keys = [item["reason_key"] for item in queue(app).json()["items"]]
    assert keys == sorted(key(text) for text in SAMPLED[1:])
    assert len(queue(app, limit=1).json()["items"]) == 1
    # The second pass offers only texts with a first answer, and never that answer.
    second = queue(app, **{"pass": 2})
    assert [item["reason_text"] for item in second.json()["items"]] == [FIRST]
    assert set(second.json()["items"][0]) == {"reason_key", "reason_text", "line_ids", "minutes"}
    assert "Signal failures" not in second.text


def test_the_second_pass_is_d80s_first_30_in_its_own_md5_order(app: FastAPI, conn: Conn) -> None:
    texts = [f"minor delays due to a signal failure at stop {n}" for n in range(40)]
    for text in texts:
        conn.execute(
            "insert into reason (reason_text, line_ids, minutes, first_seen, last_seen,"
            " sample_cause, sample_of) values (%s, 'bakerloo', 1, '2026-11-04', '2026-11-04',"
            " 'Signal failures', 40)",
            (text,),
        )
        conn.execute(
            "insert into decision (decision_id, reason_key, pass, cause)"
            " values (gen_random_uuid(), md5(%s), 1, 'Signal failures')",
            (text,),
        )
    everything = SAMPLED + texts
    for text in SAMPLED:
        decide(app, text, "Signal failures")
    # Worked out apart from the database.
    order = sorted(everything, key=lambda t: hashlib.md5(("d80-2" + key(t)).encode()).hexdigest())
    first_30 = order[:30]
    answered = first_30[0]
    assert decide(app, answered, "Signal failures", decision_pass=2).status_code == 201
    items = queue(app, **{"pass": 2}).json()["items"]
    assert [item["reason_text"] for item in items] == [t for t in first_30 if t != answered]


def test_gaps_only_once_the_sample_is_finished_longest_first(app: FastAPI, conninfo: str) -> None:
    assert queue(app, set="gaps").status_code == 409
    for text in SAMPLED:
        assert decide(app, text, "Other named cause", note="checked").status_code == 201
    gaps = queue(app, set="gaps").json()["items"]
    unsampled = [t for t, (c, s) in TEXTS.items() if c == "No cause given" and not s]
    assert [g["reason_text"] for g in gaps] == unsampled[::-1]
    assert queue(app, set="gaps", **{"pass": 2}).status_code == 422
    rules_changed = desk.create_app(conninfo, judge="rule@notloadedyet")
    assert queue(rules_changed, set="gaps").status_code == 409


def test_answer_codes(app: FastAPI) -> None:
    body = {"decision_id": str(uuid.uuid4()), "decision_pass": 1, "cause": "Signal failures"}
    url = f"/reasons/{key(FIRST)}/decisions"
    first = call(app, "POST", url, json=body, headers=LOCAL)
    assert first.status_code == 201
    assert first.json()["cause"] == "Signal failures"
    replay = call(app, "POST", url, json=body, headers=LOCAL)
    assert (replay.status_code, replay.json()) == (200, first.json())
    changed = call(app, "POST", url, json={**body, "cause": "Faulty trains"}, headers=LOCAL)
    assert changed.status_code == 409
    assert decide(app, FIRST, "Faulty trains").status_code == 409
    unknown = call(app, "POST", f"/reasons/{key('no such text')}/decisions", json=body)
    assert unknown.status_code == 404


def test_replacing_an_answer(app: FastAPI) -> None:
    first = decide(app, FIRST, "Signal failures").json()["decision_id"]
    assert decide(app, FIRST, "Faulty trains", supersedes=first).status_code == 422
    second = decide(app, FIRST, "Faulty trains", supersedes=first, note="misread")
    assert second.status_code == 201
    stale = decide(app, FIRST, "Signal failures", supersedes=first, note="again")
    assert stale.status_code == 409
    other_text = decide(app, SAMPLED[1], "Faulty trains", supersedes=first, note="wrong text")
    assert other_text.status_code == 409
    assert no_database_text(stale) and no_database_text(other_text)


@pytest.mark.parametrize(
    "fields",
    [
        {"cause": "Leaves on the line"},
        {"cause": "Other named cause"},
        {"cause": "Other named cause", "note": "   "},
        {"cause": "Other named cause", "note": ""},
        {"note": "a hidden\u202eoverride"},
        {"note": "line one\nline two"},
        {"note": "a bell\x07"},
        {"decision_pass": 0},
        {"decision_pass": 3},
        {"decision_pass": "1"},
        {"decision_pass": True},
        {"judge": "me"},
    ],
)
def test_refused_answers(app: FastAPI, fields: dict[str, Any]) -> None:
    response = decide(app, FIRST, **({"cause": "Signal failures"} | fields))
    assert response.status_code == 422
    assert no_database_text(response)
    assert call(app, "GET", f"/reasons/{key(FIRST)}").json()["decisions"] == []


def test_eight_first_answers_at_once_store_one(app: FastAPI) -> None:
    url = f"/reasons/{key(FIRST)}/decisions"
    bodies = [
        {"decision_id": str(uuid.uuid4()), "decision_pass": 1, "cause": "Signal failures"}
        for _ in range(8)
    ]
    responses = asyncio.run(_send(app, [("POST", url, {"json": b}) for b in bodies]))
    assert sorted(r.status_code for r in responses) == [201] + [409] * 7


def test_the_same_answer_sent_eight_times_at_once_is_one_answer(app: FastAPI) -> None:
    url = f"/reasons/{key(FIRST)}/decisions"
    body = {"decision_id": str(uuid.uuid4()), "decision_pass": 1, "cause": "Signal failures"}
    responses = asyncio.run(_send(app, [("POST", url, {"json": body})] * 8))
    assert sorted(r.status_code for r in responses) == [200] * 7 + [201]


def test_eight_replacements_at_once_store_one(app: FastAPI) -> None:
    first = decide(app, FIRST, "Signal failures").json()["decision_id"]
    url = f"/reasons/{key(FIRST)}/decisions"
    bodies = [
        {
            "decision_id": str(uuid.uuid4()),
            "decision_pass": 1,
            "cause": "Faulty trains",
            "note": f"try {n}",
            "supersedes": first,
        }
        for n in range(8)
    ]
    responses = asyncio.run(_send(app, [("POST", url, {"json": b}) for b in bodies]))
    assert sorted(r.status_code for r in responses) == [201] + [409] * 7


def test_history_shows_the_rules_answer_only_once_decided(app: FastAPI) -> None:
    before = call(app, "GET", f"/reasons/{key(FIRST)}").json()
    assert before["reason_text"] == FIRST
    assert "Signal failures" not in json.dumps(before)
    decide(app, FIRST, "Faulty trains")
    after = call(app, "GET", f"/reasons/{key(FIRST)}").json()
    assert after["sample_cause"] == "Signal failures"
    assert after["rules"] == [{"judge": JUDGE, "cause": "Signal failures"}]
    assert [d["cause"] for d in after["decisions"]] == ["Faulty trains"]
    assert call(app, "GET", f"/reasons/{key('no such text')}").status_code == 404


def test_agreement_per_cause(app: FastAPI) -> None:
    decide(app, SAMPLED[0], "Signal failures")
    decide(app, SAMPLED[1], "Faulty trains")
    decide(app, SAMPLED[2], "Faulty trains")
    # A text outside the sample never counts.
    decide(app, "part suspended due to damage to the track", "Other named cause", note="damage")
    response = call(app, "GET", "/agreement", params={"judge": JUDGE})
    assert response.json()["causes"] == [
        {"cause": "Faulty trains", "read": 1, "agreed": 1},
        {"cause": "Signal failures", "read": 2, "agreed": 1},
    ]
    assert call(app, "GET", "/agreement", params={"judge": "rule@unknown"}).status_code == 404


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("127.0.0.1:8765", 200),
        ("localhost:8765", 200),
        ("desk.example.com", 400),
        ("127.0.0.1.evil.example", 400),
        ("localhost.", 400),
        ("", 400),
    ],
)
def test_only_a_local_host_is_served(app: FastAPI, host: str, status: int) -> None:
    assert call(app, "GET", "/health", headers={"Host": host}).status_code == status


def test_a_write_from_a_foreign_origin_is_refused(app: FastAPI) -> None:
    body = {"decision_id": str(uuid.uuid4()), "decision_pass": 1, "cause": "Signal failures"}
    url = f"/reasons/{key(FIRST)}/decisions"
    for origin in ("http://evil.example", "http://127.0.0.1:3000", "null"):
        response = call(app, "POST", url, json=body, headers={"Origin": origin})
        assert response.status_code == 403
        assert "access-control-allow-origin" not in response.headers
    assert call(app, "GET", f"/reasons/{key(FIRST)}").json()["decisions"] == []


def test_docs_are_off_unless_asked_for(app: FastAPI, conninfo: str) -> None:
    assert call(app, "GET", "/docs").status_code == 404
    assert call(app, "GET", "/openapi.json").status_code == 404
    with_docs = desk.create_app(conninfo, judge=JUDGE, docs=True)
    assert call(with_docs, "GET", "/openapi.json").status_code == 200


def test_one_log_line_per_request_without_the_text_or_note(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="mtd_review.app"):
        decide(app, FIRST, "Other named cause", note="a private note")
    records = [r for r in caplog.records if r.name == "mtd_review.app"]
    assert len(records) == 1
    line = json.dumps(records[0].__dict__, default=str)
    assert records[0].__dict__["status"] == 201
    assert FIRST not in line and "a private note" not in line


def test_the_page(app: FastAPI) -> None:
    response = call(app, "GET", "/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert '"Signal failures"' in response.text
    assert response.headers["x-frame-options"] == "DENY"
    # The page asks only for the queue and sends answers; it never reads
    # history, the rules' answers or agreement, so neither pass can show them.
    page = PAGE.read_text()
    assert page.count("fetch(") == 2
    assert 'fetch("/queue?"' in page and "fetch(`/reasons/${current.reason_key}/decisions`" in page
    assert "/agreement" not in page


def test_the_server_binds_to_loopback_only() -> None:
    with pytest.raises(SystemExit):
        entry.parse_args(["--host", "0.0.0.0"])
    assert entry.HOST == "127.0.0.1"
    assert entry.parse_args(["--port", "9000"]).port == 9000
