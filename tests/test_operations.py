import hashlib
import json
import sqlite3
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

import advisory
import decision
from app import make_app
from worker import Gateway


@pytest.fixture
def secured(tmp_path, monkeypatch):
    file = tmp_path / "accounts.json"
    records = {}
    headers = []
    for i, role in enumerate(["user", "user", "operator", "auditor"]):
        token = str(i) * 40
        records[hashlib.sha256(token.encode()).hexdigest()] = {
            "subject": f"org/{i}",
            "role": role,
        }
        headers.append({"Authorization": "Bearer " + token})
    file.write_text(json.dumps(records))
    monkeypatch.setenv("DESK_ACCESS_FILE", str(file))
    monkeypatch.setenv("DESK_LLM", "0")
    monkeypatch.setenv("DESK_LOCAL_AGENT", "0")
    db = tmp_path / "desk.db"
    with TestClient(make_app(db)) as c:
        yield c, headers, db


def test_roles_ownership_and_duplicate_confirmation(secured):
    c, (a, b, op, auditor), db = secured
    assert c.get("/health").json()["access_control"]
    assert c.get("/metrics").status_code == 401
    assert c.get("/metrics", headers=op).status_code == 403
    assert c.get("/metrics", headers=auditor).status_code == 200
    assert c.post("/triage", headers=a, json={"text": "x"}).status_code == 403
    assert c.post("/triage", headers=op, json={"text": "x"}).status_code == 503
    state = c.post("/team", headers=a, json={"text": "申请 Visio 用途=制图"}).json()[
        "items"
    ][0]["state"]
    ref = {"session": state["session"], "request": state["draft"]["request"]}
    assert (
        c.patch(
            "/draft", headers=b, json={**ref, "version": 1, "fields": {"软件": "x"}}
        ).status_code
        == 404
    )
    assert c.post("/confirm", headers=b, json=ref).status_code == 404
    assert c.post("/confirm", headers=a, json=ref).status_code == 200
    for url in ("/confirm", "/ticket"):
        assert c.post(url, headers=b, json=ref).status_code == 404
    assert c.post("/confirm", headers=a, json=ref).json()["replayed"]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tickets").fetchone() == (1,)


def test_explicit_feedback_recall_and_erasure(secured):
    c, (a, b, *_), db = secured
    s = c.post("/chat", headers=a, json={"text": "打印机离线 位置=A 编号=P"}).json()
    ref = {"session": s["session"], "version": 1}
    key = c.post("/memory", headers=a, json=ref).json()["key"]
    device = {"X-Device-Key": key}
    data = {**ref, "guide": "PR-01", "outcome": "failed"}
    assert c.post("/feedback", json=data, headers=b | device).status_code == 404
    assert (
        c.post(
            "/feedback", json={**data, "guide": "AV-01"}, headers=a | device
        ).status_code
        == 409
    )
    assert c.post("/feedback", json=data, headers=a | device).status_code == 200
    assert not c.post("/chat", headers=b | device, json={"text": "打印机离线"}).json()[
        "recalled"
    ]
    s = c.post("/chat", headers=a | device, json={"text": "打印机离线"}).json()
    assert s["recalled"]["编号"] == "P"
    s = c.post(
        "/chat",
        headers=a | device,
        json={"session": s["session"], "version": 1, "text": "使用已存设备"},
    ).json()
    assert "avoid_repeat" in s["trace"] and not s["sources"]
    assert c.delete("/memory", headers=a | device).status_code == 200
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM outcomes").fetchone() == (0,)


def state():
    return {
        "issue": "打印机离线",
        "topic": "printer",
        "text": "打印机离线",
        "fields": {"位置": "A", "编号": "P"},
        "trace": [],
    }


def test_selective_recovery_does_not_overwrite_good_evidence(monkeypatch):
    monkeypatch.delenv("DESK_INCIDENTS_FILE", raising=False)
    monkeypatch.setattr(
        decision, "decide", lambda *args: pytest.fail("unnecessary request")
    )
    assert decision.recover(state())["sources"][0]["id"] == "PR-01"
    clarified = decision.recover(
        {**state(), "topic": "projector", "text": "投影仪黑屏", "issue": "投影仪黑屏"}
    )
    assert clarified["phase"] == "clarify" and not clarified.get("sources")


def test_selective_recovery_reuses_observation_on_timeout(monkeypatch):
    monkeypatch.delenv("DESK_INCIDENTS_FILE", raising=False)

    def fail(*args, **kw):
        raise RuntimeError("search down")

    def offline(context, actions, remaining):
        assert context["observations"][0]["result"] == "search_unavailable"
        assert "requery" in actions and "search" not in actions
        raise httpx.ReadTimeout("busy")

    monkeypatch.setattr(decision.KB, "lookup", fail)
    monkeypatch.setattr(decision, "decide", offline)
    s = decision.recover(state())
    assert "planner_fallback" in s["trace"] and not s["sources"]
    assert not s.get("draft")


def test_auto_recovers_empty_result_with_new_query(monkeypatch):
    monkeypatch.delenv("DESK_INCIDENTS_FILE", raising=False)
    original = decision.KB.lookup
    queries = []

    def search(q, *args, **kwargs):
        queries.append(q)
        if "打印队列" not in q:
            return []
        return original(q, *args, **kwargs)

    def plan(context, actions, remaining):
        if "requery" in actions:
            return {"action": "requery", "query": "打印队列"}, {}
        return {"action": "cite:PR-01", "query": ""}, {}

    monkeypatch.setattr(decision.KB, "lookup", search)
    monkeypatch.setattr(decision, "decide", plan)
    s = decision.recover(state(), retry_transient=True)
    assert "recover_search" in s["trace"] and "retry_search" not in s["trace"]
    assert queries[-1] != queries[0] and s["sources"][0]["id"] == "PR-01"


@pytest.mark.parametrize("bad", ["confirm", "cite:AV-02", "cite:PR-01", "status", []])
def test_menu_enforced(monkeypatch, bad):
    monkeypatch.delenv("DESK_INCIDENTS_FILE", raising=False)
    monkeypatch.setattr(
        decision, "decide", lambda *args: ({"action": bad, "query": ""}, {})
    )
    s = decision.run(state())
    assert "planner_fallback" in s["trace"] and not s.get("draft")


def test_observation_retry_and_memory_guard(monkeypatch):
    monkeypatch.delenv("DESK_INCIDENTS_FILE", raising=False)
    responses = iter(["search", "requery", "cite:PR-01"])

    def choose(context, actions, budget):
        action = next(responses)
        if action == "requery":
            assert context["observations"][-1]["result"] == "search_unavailable"
            assert "search" not in actions
        return {"action": action, "query": "打印机队列"}, {"total_tokens": 8}

    original = decision.rank
    attempts = []

    def rank(kb, query, topic):
        attempts.append(query)
        if len(attempts) == 1:
            raise RuntimeError
        return original(kb, query, topic)

    monkeypatch.setattr(decision, "decide", choose)
    monkeypatch.setattr(decision, "rank", rank)
    s = decision.run(state())
    assert s["sources"][0]["id"] == "PR-01" and s["decision"]["tokens"] == 24
    assert attempts[0] != attempts[1]
    monkeypatch.setattr(
        decision, "decide", lambda *a: ({"action": "cite:PR-01", "query": ""}, {})
    )
    assert not decision.run(
        {**state(), "experience": {"outcome": "failed", "id": "PR-01"}}
    )["sources"]


def test_gateway_binding_and_no_redirect():
    def mock(req):
        assert req.headers["idempotency-key"] == "unique"
        return httpx.Response(201, json={"event": "unique", "receipt": "INC-123"})

    assert (
        Gateway(
            "https://example.org/api", "token", transport=httpx.MockTransport(mock)
        )("unique", {})
        == "INC-123"
    )
    for status in [201, 302, 500]:

        def bad(req, status=status):
            return httpx.Response(status, json={"event": "wrong", "receipt": "X"})

        with pytest.raises(OSError):
            Gateway(
                "https://example.org/api", "token", transport=httpx.MockTransport(bad)
            )("unique", {})
    with pytest.raises(ValueError):
        Gateway("http://example.org", "token")


def test_agent_cannot_skip_risk(monkeypatch):
    ctx = dict.fromkeys(advisory.Context.model_fields, "test")
    body = advisory.Request(text="ubuntu sound", context=ctx)
    seq = iter(["similar", "finish"])
    monkeypatch.setattr(
        advisory, "decide", lambda *a, **kw: ({"action": next(seq), "query": ""}, {})
    )
    monkeypatch.setattr(advisory, "related", lambda *a: [])
    out = advisory.advise(body, None, lambda ctx: {"advice": "review"}, None, True)
    assert out["observations"] == ["similar:empty", "policy:risk"]
    assert out["advisory_only"]


def test_rerank_and_read_only_links(tmp_path):
    from public_cases import related, rerank

    path = tmp_path / "questions.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE VIRTUAL TABLE docs USING fts5(title,body)")
        conn.execute("INSERT INTO docs VALUES('wifi adapter','ubuntu')")
    assert related(path, "wifi") == [
        {"source": "Ask Ubuntu", "url": "https://askubuntu.com/questions/1"}
    ]
    assert related(path, "?? OR *") == []
    assert rerank("wifi adapter", [(1, "wifi"), (2, "wifi adapter")]) == [2, 1]
