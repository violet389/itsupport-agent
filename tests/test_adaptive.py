from contextlib import contextmanager
import sqlite3
from fastapi.testclient import TestClient
import observability
import memory
import team
from adaptive import evidence
from app import make_app
from toolbox import KB


def test_only_failed_worker_replanned(monkeypatch, tmp_path):
    original = team.agent.invoke
    topics = []

    def simulate(s):
        topics.append(s["topic"])
        if s["topic"] == "printer" and not s.get("recovery"):
            raise RuntimeError("transient")
        return original(s)

    monkeypatch.setattr(team.agent, "invoke", simulate)
    with TestClient(make_app(tmp_path / "desk.db")) as c:
        r = c.post(
            "/team",
            json={
                "text": "打印机离线 位置=A 编号=P；申请 Visio 用途=设计；WiFi 断网 位置=B"
            },
        ).json()
        assert [v["outcome"] for v in r["summary"]] == ["guide", "draft", "guide"]
        assert len({v["worker"] for v in r["summary"]}) == 3
        assert "replan_local" in r["items"][0]["state"]["trace"]
        assert sorted(topics) == ["network", "printer", "printer", "software"]


def test_evidence_controls_answer(monkeypatch):
    trace = []
    calls = []

    def score(q, docs):
        calls.append(q)
        return [-9 if len(calls) == 1 else 5] * len(docs)

    monkeypatch.setattr(KB, "cross", score)
    assert evidence(KB, "打印机卡纸", "printer", None, [], trace)[0]["id"] == "PR-01"
    assert "refine" in trace and len(set(calls)) == 2
    monkeypatch.setattr(KB, "cross", lambda q, docs: [-10] * len(docs))
    assert not evidence(KB, "打印机卡纸", "printer", None, [], trace)
    assert "low_evidence" in trace


def test_private_faults_and_summary(tmp_path, monkeypatch):
    c = sqlite3.connect(":memory:")
    c.executescript(memory.SCHEMA)
    s = {
        "phase": "guide",
        "fields": {"位置": "A", "编号": "P"},
        "topic": "printer",
        "issue": "打印机离线 secret",
    }
    key = memory.remember(c, None, s)["key"]
    other = memory.remember(c, None, {**s, "issue": "打印机卡纸"})["key"]
    monkeypatch.setattr(KB, "semantic", True)

    def vec(texts):
        import numpy as np
        assert "卡纸" not in str(texts) and "secret" not in str(texts)
        return np.ones((len(texts), 1))

    monkeypatch.setattr(KB, "vectors", vec)
    assert (
        memory.matches(c, key, "脱机", memory.recall(c, key), KB)["printer"]["fields"]
        == s["fields"]
    )
    memory.forget(c, key)
    assert not memory.matches(c, key, "脱机", {"printer": {}}, KB)
    assert memory.recall(c, other)
    c.close()
    monkeypatch.undo()
    with TestClient(make_app(tmp_path / "s.db")) as api:
        q = {"text": "打印机卡纸"}
        for _ in range(6):
            row = api.post("/chat", json=q).json()
            q = {
                "text": "仍在排查",
                "session": row["session"],
                "version": row["version"],
            }
        assert row["summary"]["archived"] == 3 and len(row["turns"]) == 3


def test_minimal_telemetry(monkeypatch):
    spans = []

    class Sink:
        @contextmanager
        def start_as_current_observation(self, **k):
            spans.append(k)
            yield

    monkeypatch.setenv("DESK_LANGFUSE", "1")
    monkeypatch.setattr(observability, "backend", Sink)
    assert observability.record(
        {
            "phase": "guide",
            "trace": ["secret", "search"],
            "text": "secret",
            "diagnostics": {"duration_ms": 1},
        }
    )
    assert "secret" not in str(spans) and len(spans) == 2
