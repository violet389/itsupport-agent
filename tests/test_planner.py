import json
import sqlite3
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

import planner
import workflow
from app import make_app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DESK_PLANNER", "1")
    monkeypatch.setenv("DESK_LLM", "0")
    monkeypatch.delenv("DESK_INCIDENTS_FILE", raising=False)
    with TestClient(make_app(tmp_path / "db")) as c:
        yield c


def send(client, text, last=None):
    body = {"text": text}
    if last:
        body.update(session=last["session"], version=last["version"])
    result = client.post("/chat", json=body)
    assert result.status_code == 200
    return result.json()


def test_status_match_and_confirmation(client, tmp_path, monkeypatch):
    path = tmp_path / "incidents.json"
    path.write_text(
        json.dumps(
            [
                {
                    "topic": "network",
                    "location": "A",
                    "id": "INC-7",
                    "starts": 0,
                    "ends": 4102444800,
                }
            ]
        )
    )
    monkeypatch.setenv("DESK_INCIDENTS_FILE", str(path))
    state = send(client, "办公网断网 位置=A")
    assert "INC-7" in state["reply"] and "search" not in state["trace"]
    assert not state["sources"] and not state.get("draft")
    draft = send(client, "转人工", state)
    assert draft["phase"] == "draft" and "plan" not in draft["trace"]
    with closing(sqlite3.connect(tmp_path / "db")) as c:
        assert c.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
    assert client.get("/metrics").json()["counts"]["incident_match"] == 1


def test_team_isolated_no_cross_location_or_expired(monkeypatch, client, tmp_path):
    active = {
        "location": "A",
        "topic": "network",
        "id": "INC-7",
        "starts": 0,
        "ends": 4102444800,
    }
    path = tmp_path / "incidents.json"
    path.write_text(json.dumps([active, {**active, "location": "B", "ends": 1}]))
    monkeypatch.setenv("DESK_INCIDENTS_FILE", str(path))
    results = client.post(
        "/team",
        json={
            "text": "办公网断网 位置=A；办公网断网 位置=B；打印机离线 位置=A 编号=P3"
        },
    ).json()["items"]
    a, b, c = [row["state"] for row in results]
    assert "INC-7" in a["reply"] and "INC-7" not in str([b, c])
    assert [s["sources"][0]["id"] for s in (b, c)] == ["NET-01", "PR-01"]


def test_missing_status_and_guide_recovery(monkeypatch, client, tmp_path):
    monkeypatch.setenv("DESK_INCIDENTS_FILE", str(tmp_path / "absent"))
    original = planner.KB.lookup

    def fail_first(text, topic=None, **kw):
        if topic and "外接屏" in text:
            raise RuntimeError("private detail")
        return original(text, topic, **kw)

    monkeypatch.setattr(planner.KB, "lookup", fail_first)
    state = send(client, "投影仪有线连接外接屏黑屏 会议室=A 型号=PX8")
    assert all(
        code in state["trace"]
        for code in ("status_unavailable", "search_unavailable", "refine")
    )
    assert state["sources"][0]["id"] == "AV-01" and "private detail" not in str(state)


def test_clarify_and_avoid_repeat(client):
    state = send(client, "投影仪黑屏 会议室=B 型号=PX1")
    assert state["phase"] == "clarify" and not state["sources"]
    second = send(client, "无线投屏", state)
    assert second["guides_seen"] == ["AV-02"]
    again = send(client, "补查其他方案", second)
    assert (
        "handoff" in again["trace"]
        and not again["sources"]
        and again["guides_seen"] == ["AV-02"]
    )


def test_deepseek_http_contract(monkeypatch, client):
    monkeypatch.setenv("AGENT_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "dummy")
    monkeypatch.setenv("AGENT_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("DESK_LLM", "1")
    calls = []

    def post(url, **kwargs):
        assert url == "https://api.deepseek.com/chat/completions"
        req = kwargs["json"]
        assert (
            req["model"] == "deepseek-flash" and req["thinking"]["type"] == "disabled"
        )
        assert req["response_format"] == {"type": "json_object"}
        assert kwargs["headers"]["Authorization"] == "Bearer dummy"
        payload = json.loads(req["messages"][1]["content"])
        calls.append(payload)
        if len(calls) == 1:
            reply = {"topic": "printer", "fields": {}}
        elif len(calls) == 2:
            assert payload["actions"] == ["search", "handoff"]
            reply = {"action": "search"}
        else:
            assert payload["observations"] == [{"action": "search", "result": "found"}]
            reply = {"action": "guide:PR-01"}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": json.dumps(reply)}}]},
        )

    monkeypatch.setattr(httpx, "post", post)
    state = send(client, "打印机离线 位置=A 编号=K7")
    assert (
        len(calls) == 3
        and "guide:PR-01" in state["trace"]
        and "planner_fallback" not in state["trace"]
    )


@pytest.mark.parametrize("action", ["submit", "guide:AV-01", "search", []])
def test_reject_unlisted_or_repeated_action(monkeypatch, action):
    answers = iter([{"action": "search"}, {"action": action}])
    monkeypatch.setattr(planner, "ask", lambda *a: (next(answers), {}))
    result = planner.resolve(
        {
            "trace": [],
            "text": "打印机",
            "topic": "printer",
            "fields": {},
            "issue": "打印机离线",
            "preferences": {"printer": {"编号": "secret"}},
        },
        True,
    )
    assert "planner_fallback" in result["trace"]
    assert result["sources"][0]["id"] == "PR-01" and not result.get("draft")


def test_unavailable_index_does_not_break_service(client, monkeypatch):
    def fail(*a, **kw):
        raise RuntimeError("private failure")

    monkeypatch.setattr(planner.KB, "lookup", fail)
    state = send(client, "打印机离线 位置=A 编号=P1")
    assert "route_unavailable" in state["trace"] and "handoff" in state["trace"]
    assert "private failure" not in str(state)
    assert send(client, "转人工", state)["phase"] == "draft"


def test_no_planner_for_software_or_draft(monkeypatch, client):
    monkeypatch.setattr(
        workflow, "resolve", lambda *a: pytest.fail("unexpected planner")
    )
    draft = send(client, "软件=Office 用途=报表")
    assert draft["phase"] == "draft"
    assert send(client, "确认", draft)["phase"] == "draft"
