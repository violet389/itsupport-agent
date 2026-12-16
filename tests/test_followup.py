from fastapi.testclient import TestClient

from app import make_app


def test_second_search_preserves_manual_history(tmp_path, monkeypatch):
    monkeypatch.delenv("DESK_LLM", raising=False)
    with TestClient(make_app(tmp_path / "flow.db")) as client:
        state = {}

        def say(text):
            result = client.post("/chat", json={"text": text, **state}).json()
            state.update(session=result["session"], version=result["version"])
            return result

        assert say("投影仪黑屏 会议室=301 型号=PX")["guides_seen"] == ["AV-01"]
        assert say("无线投屏搜不到 AirPlay")["guides_seen"] == ["AV-01", "AV-02"]
        assert not say("补查其他方案")["sources"]
        assert say("转人工")["draft"]["guides"] == ["AV-01", "AV-02"]
