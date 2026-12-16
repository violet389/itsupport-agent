import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import delivery
from app import make_app
from evaluate_delivery import run
from worker import DemoDesk


@pytest.fixture
def draft(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_LLM", "0")
    db = tmp_path / "desk.db"
    with TestClient(make_app(db)) as c:
        state = c.post("/chat", json={"text": "申请安装 Visio 用途=绘图"}).json()
        key = {"session": state["session"], "request": state["draft"]["request"]}
        yield db, c, key


def test_recover_lost_ack():
    assert run() == {
        "old_confirmation_http": 409,
        "confirmations": 5,
        "replays": 4,
        "distinct_local_ids": 1,
        "before_lease_expiry": "idle",
        "after_lease_expiry": "delivered",
        "late_ack": "superseded",
        "delivery_attempts": 2,
        "receiver_rows": 1,
        "receipt": "DEMO-000001",
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"用途": " "},
        {"软件": "Visio", "用途": " "},
        {"用途": "a", "软件": "V", "编号": "3"},
        {"软件": "Visio", "用途": "x" * 61},
    ],
)
def test_bad_revision(draft, fields):
    _, c, key = draft
    assert (
        c.patch("/draft", json={**key, "version": 1, "fields": fields}).status_code
        == 422
    )
    assert c.post("/confirm", json=key).is_success


def test_atomic_rollback(draft, monkeypatch):
    db, c, key = draft

    def fail(*a):
        raise sqlite3.OperationalError("disk unavailable")

    with monkeypatch.context() as m:
        m.setattr(delivery, "enqueue", fail)
        with pytest.raises(sqlite3.OperationalError):
            c.post("/confirm", json=key)
    assert c.post("/ticket", json=key).status_code == 404
    assert not c.post("/confirm", json=key).json()["replayed"]


def test_revision_and_confirm_are_mutually_exclusive(draft):
    db, c, key = draft
    edit = {**key, "version": 1, "fields": {"软件": "Visio", "用途": "制图"}}
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(c.patch, "/draft", json=edit)
        b = pool.submit(c.post, "/confirm", json=key)
        assert sorted([a.result().status_code, b.result().status_code]) == [200, 409]


def test_concurrent_delivery_and_isolation(draft):
    db, c, key = draft
    c.post("/confirm", json=key)
    assert c.post("/ticket", json={**key, "session": "a" * 32}).status_code == 404

    def receive(event, payload):
        assert "session" not in payload and "request" not in payload
        assert event != key["request"]
        return "DEMO"

    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: delivery.dispatch(db, receive), range(6)))
    assert results.count("delivered") == 1 and results.count("idle") == 5
    assert c.post("/ticket", json=key).json()["receipt"] == "DEMO"


def test_backoff_and_recovery(draft, tmp_path):
    db, c, key = draft
    ticket = c.post("/confirm", json=key).json()["ticket"]
    events = []

    def offline(event, payload):
        events.append(event)
        raise OSError("unavailable")

    now = 2**33
    for i in range(1, 6):
        assert delivery.dispatch(db, offline, lambda: now) == (
            "dead" if i == 5 else "retry"
        )
        assert delivery.dispatch(db, offline, lambda: now + 2**i - 1) == "idle"
        now += 2**i
    assert c.post("/ticket", json=key).json()["status"] == "dead"
    assert delivery.requeue(db, ticket) and not delivery.requeue(db, ticket)
    assert delivery.dispatch(db, DemoDesk(tmp_path / "external.db")) == "delivered"
    assert not delivery.requeue(db, ticket)
    with closing(sqlite3.connect(tmp_path / "external.db")) as con:
        assert set(events) == {con.execute("SELECT event FROM requests").fetchone()[0]}


def test_final_crash_not_stuck(draft):
    db, c, key = draft
    c.post("/confirm", json=key)
    for i in range(delivery.MAX_ATTEMPTS):
        assert delivery.claim(db, 2**33 + delivery.LEASE_SECONDS * i)
    assert delivery.claim(db, 2**34) is None
    assert c.post("/ticket", json=key).json()["status"] == "dead"
