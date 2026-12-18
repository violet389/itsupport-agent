"""Contrastive API regression cases for corrections and missing evidence."""

import pytest
from fastapi.testclient import TestClient

CASES = [
    ("投影仪不是HDMI，是无线投屏搜不到", "AV-02"),
    ("投影仪没用无线投屏，HDMI无信号", "AV-01"),
    ("投影仪没接视频线，AirPlay找不到", "AV-02"),
    ("投影仪 HDMI 和无线投屏都黑屏", None),
    ("投影仪不是无线投屏", None),
    ("投影仪没用HDMI", None),
    ("投影仪 HDMI 黑屏", "AV-01"),
    ("投影仪无线投屏搜不到", "AV-02"),
]


@pytest.mark.parametrize("query, expected", CASES)
def test_corrections(query, expected, monkeypatch, tmp_path):
    monkeypatch.setenv("DESK_LLM", "0")
    monkeypatch.setenv("DESK_LANGFUSE", "0")
    monkeypatch.setenv("DESK_PLANNER", "1")
    from app import make_app

    with TestClient(make_app(tmp_path / "desk.db")) as c:
        response = c.post("/chat", json={"text": query + " 会议室=A 型号=PX"})
        state = response.raise_for_status().json()
        if expected:
            assert [d["id"] for d in state["sources"]] == [expected]
        else:
            assert state["phase"] == "clarify" and not state.get("sources")
            again = c.post(
                "/chat",
                json={"session": state["session"], "version": 1, "text": "无线投屏"},
            )
            assert again.raise_for_status().json()["sources"][0]["id"] == "AV-02"
