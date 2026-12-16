import sqlite3
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

import workflow
from app import make_app
from workflow import KB


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DESK_LLM", raising=False)
    with TestClient(make_app(tmp_path / "demo.db")) as c:
        yield c


def chat(client, text, state=None):
    previous = {k: state[k] for k in ("session", "version")} if state else {}
    r = client.post("/chat", json={**previous, "text": text})
    assert r.status_code == 200
    return r.json()


def prepare(client):
    s = chat(client, "投影仪无法连接")
    assert s["phase"] == "collect"
    s = chat(client, "会议室=A301 型号=PX8", s)
    assert s["sources"][0]["id"] == "AV-01"
    s = chat(client, "仍未解决，转人工", s)
    assert s["phase"] == "draft"
    assert s["draft"]["fields"] == {"会议室": "A301", "型号": "PX8"}
    return s, {"session": s["session"], "request": s["draft"]["request"]}


def test_home(client):
    assert "ITSupport Agent" in client.get("/").text


def test_confirmation_and_replay(client, tmp_path):
    s, body = prepare(client)
    with sqlite3.connect(tmp_path / "demo.db") as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 0
    with ThreadPoolExecutor(5) as pool:
        results = list(
            pool.map(lambda _: client.post("/confirm", json=body).json(), range(5))
        )
    assert len({r["ticket"] for r in results}) == 1
    assert sum(r["replayed"] for r in results) == 4


def test_cancel(client):
    s, body = prepare(client)
    assert chat(client, "取消", s)["phase"] == "closed"
    assert client.post("/confirm", json=body).status_code == 409


def test_isolation(client):
    _, a = prepare(client)
    _, b = prepare(client)
    assert (
        client.post("/confirm", json={**a, "request": b["request"]}).status_code == 409
    )


def test_unknown(client):
    assert chat(client, "天气怎么样")["phase"] == "unknown"


def test_software(client):
    s = chat(client, "申请安装 Visio")
    s = chat(client, "用途=画图", s)
    assert s["draft"]["fields"] == {"软件": "Visio", "用途": "画图"}


def test_stale(client):
    s = chat(client, "打印机离线")
    assert chat(client, "位置=二楼 编号=P02", s)["phase"] == "guide"
    assert (
        client.post(
            "/chat", json={"text": "取消", "session": s["session"], "version": 1}
        ).status_code
        == 409
    )


def test_model_timeout(client, monkeypatch):
    monkeypatch.setenv("DESK_LLM", "1")

    def fail(*args):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(workflow, "ask", fail)
    s = chat(client, "打印机离线")
    assert "model_fallback" in s["trace"] and s["phase"] == "collect"


def test_model_cannot_confirm(client, monkeypatch):
    monkeypatch.setenv("DESK_LLM", "1")
    monkeypatch.setattr(
        workflow,
        "ask",
        lambda *a: (
            {"topic": "software", "fields": {"用途": "虚构"}, "phase": "done"},
            {},
        ),
    )
    s = chat(client, "请申请 Visio")
    assert s["phase"] == "collect" and "用途" not in s["fields"]


@pytest.mark.parametrize(
    "query,doc",
    [
        ("无线投屏搜不到", "AV-02"),
        ("投影仪黑屏", "AV-01"),
        ("Office授权", "SW-01"),
        ("打印机卡纸", "PR-01"),
        ("WiFi断网", "NET-01"),
        ("麦克风静音", "AU-01"),
    ],
)
def test_search(query, doc):
    assert KB.lookup(query)[0]["id"] == doc
