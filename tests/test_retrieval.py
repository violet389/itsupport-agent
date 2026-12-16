import json

import pytest
from fastapi.testclient import TestClient

import workflow
from app import make_app
from benchmark import measure
from search import Search
from semantic import verify
from telemetry import Metrics


def test_metrics_do_not_store_content(tmp_path, monkeypatch):
    monkeypatch.delenv("DESK_LLM", raising=False)
    with TestClient(make_app(tmp_path / "db")) as c:
        state = c.post("/chat", json={"text": "申请安装 Visio 用途=private"}).json()
        body = {"session": state["session"], "request": state["draft"]["request"]}
        for _ in range(2):
            assert c.post("/confirm", json=body).is_success
        metrics = c.get("/metrics").json()
        assert metrics["counts"] == {"chat": 1, "draft": 1, "created": 1, "replayed": 1}
        assert "private" not in json.dumps(metrics) and state["session"] not in str(
            metrics
        )


def test_metrics_bounded():
    m = Metrics()
    assert m.snapshot()["chat_p95_ms"] is None
    for i in range(300):
        m.chat({"diagnostics": {"duration_ms": i}, "trace": ["model_fallback"]})
    assert m.snapshot() == {
        "window": 256,
        "counts": {"chat": 300, "model_fallback": 300},
        "chat_p95_ms": 287,
    }


def test_ranking_includes_misses():
    result = measure(Search(), [("HDMI", "AV-01"), ("xyz", "PR-01")])
    assert result["mrr3"] == 0.5 and result["hit1"] == 1


def test_corrupt_assets_rejected():
    with pytest.raises(ValueError, match="checksum"):
        verify("tokenizer.json", b"bad")


@pytest.mark.parametrize("second,phase", [(0.59, "unknown"), (0.51, "routed")])
def test_ambiguous_semantics(monkeypatch, second, phase):
    monkeypatch.delenv("DESK_LLM", raising=False)
    monkeypatch.setattr(
        workflow.KB,
        "lookup",
        lambda q: [
            {"topic": "audio", "score": 0.60, "cosine": 0.64, "keywords": "音频"},
            {"topic": "printer", "score": second},
        ],
    )
    assert workflow.route({"text": "话筒没反应"})["phase"] == phase
