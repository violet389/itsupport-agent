import pytest

import workflow


@pytest.mark.parametrize(
    "answer,target", [("有线连接", "AV-01"), ("无线投屏", "AV-02"), ("转人工", None)]
)
def test_close_scores_prompt_user(monkeypatch, answer, target):
    monkeypatch.delenv("DESK_LLM", raising=False)

    def close_scores(*args, **kwargs):
        return [
            dict(hit, score=0.65 - i * 0.01, cosine=0.59)
            for i, hit in enumerate(workflow.KB.docs[:2])
        ]

    monkeypatch.setattr(workflow.KB, "lookup", close_scores)
    initial = workflow.agent.invoke({"text": "视频线接上了还是一片空白"})
    second = workflow.agent.invoke({**initial, "text": "会议室=A301 型号=PX8"})
    assert second["phase"] == "clarify" and not second["sources"]
    result = workflow.agent.invoke({**second, "text": answer})
    if target:
        assert result["guides_seen"] == [target]
    else:
        assert result["phase"] == "draft" and not result["draft"]["guides"]
