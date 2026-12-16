import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import make_app
from routing import classify, semantic_vote


@pytest.mark.parametrize(
    "text",
    [
        "会议室借用",
        "能不能帮我申请年假",
        "排队等餐",
        "打印机和WiFi都坏了",
        "申请报销",
        "我要申请办公桌",
        "申请安装空调",
        "网络报修和申请安装 Visio 一起办",
        "差旅申请一直卡在审批队列里",
    ],
)
def test_reject(text):
    assert classify(text).topic is None


def test_semantic_evidence_requires_gap():
    hits = [{"topic": "printer", "cosine": 0.63}, {"topic": "audio", "cosine": 0.6}]
    assert semantic_vote(hits).topic is None
    hits[1]["cosine"] = 0.5
    assert semantic_vote(hits).topic == "printer"
    hits[0]["cosine"] = 0.53
    assert semantic_vote(hits[:1]).topic is None


def test_alias_through_followup(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_LLM", "0")
    with TestClient(make_app(tmp_path / "db")) as c:
        rows = c.post(
            "/team", json={"text": "会议室外接屏幕不亮；文件卡在队列里"}
        ).json()["items"]
        for row, fields, source in zip(
            rows, ["会议室=A301 型号=PX8", "位置=二楼 编号=P1"], ["AV-01", "PR-01"]
        ):
            assert row["routing"]["method"] == "symptom"
            s = row["state"]
            result = c.post(
                "/chat", json={"text": fields, "session": s["session"], "version": 1}
            ).json()
            assert result["sources"][0]["id"] == source
            assert result["issue"] == row["text"] and "expand_query" in result["trace"]


def test_capacity_rejected_before_creation(tmp_path):
    with TestClient(make_app(tmp_path / "db")) as c:
        response = c.post(
            "/team", json={"text": "投影仪黑屏；打印机缺纸", "capacity": 1}
        )
        assert response.status_code == 422
        with closing(sqlite3.connect(tmp_path / "db")) as db:
            assert db.execute("select count(*) from sessions").fetchone()[0] == 0
