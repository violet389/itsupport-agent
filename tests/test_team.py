import sqlite3
from contextlib import closing
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

import team
import workflow
from app import make_app


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_LLM", "0")
    with TestClient(make_app(tmp_path / "db")) as client:
        yield client


def cases(desk, text):
    response = desk.post("/team", json={"text": text})
    assert response.status_code == 200
    return response.json()["items"]


def test_parallel_and_isolated(desk, monkeypatch):
    barrier = Barrier(2, timeout=8)
    actual = team.agent.invoke

    def invoke(data):
        assert set(data) == {"topic", "text", "specialist"}
        barrier.wait()
        return actual(data)

    monkeypatch.setattr(team.agent, "invoke", invoke)
    items = cases(desk, "打印机离线 位置=西楼 编号=P1；打印机离线 位置=东楼 编号=P2")
    a, b = [i["state"] for i in items]
    assert a["session"] != b["session"] and a["fields"]["编号"] == "P1"
    assert b["fields"]["编号"] == "P2" and "西楼" not in str(b)


def test_separate_approvals(desk, tmp_path):
    a, b = [
        i["state"]
        for i in cases(desk, "申请安装 Visio 用途=画图；申请安装 Excel 用途=计算")
    ]
    with closing(sqlite3.connect(tmp_path / "db")) as db:
        assert db.execute("select count(*) from tickets").fetchone()[0] == 0
        assert (
            desk.post(
                "/confirm",
                json={"session": b["session"], "request": a["draft"]["request"]},
            ).status_code
            == 409
        )
        assert desk.post(
            "/confirm", json={"session": a["session"], "request": a["draft"]["request"]}
        ).is_success
        assert db.execute("select count(*) from tickets").fetchone()[0] == 1
        assert (
            desk.post(
                "/chat", json={"session": b["session"], "version": 1, "text": "取消"}
            ).json()["phase"]
            == "closed"
        )


def test_partial_failure(desk, monkeypatch):
    actual = team.agent.invoke

    def fail(data):
        if data["topic"] == "printer":
            raise RuntimeError("private detail")
        return actual(data)

    monkeypatch.setattr(team.agent, "invoke", fail)
    items = cases(desk, "打印机卡纸；耳机听不到；投影仪和打印机")
    assert items[0]["error"] == "unavailable" and "private detail" not in str(items)
    assert items[1]["state"]["phase"] == "collect" and items[2]["error"] == "clarify"


def test_bound(desk):
    assert (
        desk.post(
            "/team", json={"text": "打印机；耳机；WiFi；投影仪；Visio"}
        ).status_code
        == 422
    )


def test_scope_of_extraction(desk, monkeypatch):
    seen = []

    def extract(prompt, payload):
        seen.append(payload)
        return {"topic": "software", "fields": {"软件": "Visio", "用途": "画图"}}, {}

    monkeypatch.setenv("DESK_LLM", "1")
    monkeypatch.delenv("DESK_TEAM_LLM", raising=False)
    monkeypatch.setattr(workflow, "ask", extract)
    cases(desk, "打印机离线；申请 Visio")
    assert not seen
    monkeypatch.setenv("DESK_TEAM_LLM", "1")
    items = cases(desk, "打印机离线；申请 Visio")
    assert len(seen) == 2 and all(len(x["topics"]) == 1 for x in seen)
    assert not items[0]["state"]["fields"] and items[1]["state"]["phase"] == "collect"
    assert all("Visio" not in str(x) for x in seen if "printer" in x["topics"])


def test_reject_misrouted_evidence(desk, monkeypatch):
    actual = team.agent.invoke

    def wrong(data):
        return {**actual(data), "sources": [team.guide("AU-01")]}

    monkeypatch.setattr(team.agent, "invoke", wrong)
    item = cases(desk, "打印机卡纸 位置=A 编号=B")[0]
    assert item["error"] == "rejected" and "state" not in item
