"""Deterministic application evaluation. No hosted LLM or remote tracing."""

import os
import tempfile
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

CASES = [
    ("打印机离线 位置=A 编号=P1", "guide:PR-01"),
    ("无线投屏搜不到 会议室=B 型号=K", "guide:AV-02"),
    ("投影仪HDMI无信号 会议室=A 型号=PX", "guide:AV-01"),
    ("投影仪黑屏 会议室=C 型号=K", "clarify"),
    ("办公网断网 位置=园区", "guide:NET-01"),
    ("电脑麦克风没有声音 位置=楼上", "guide:AU-01"),
    ("申请安装 Visio 用途=画图", "draft"),
    ("打印机卡纸", "collect"),
    ("网络故障 位置=机房", "incident_match"),
    ("文件没出纸 位置=D 编号=P8", "guide:PR-01"),
    ("耳机听不到 位置=东楼", "guide:AU-01"),
    ("打印机离线 位置=B 编号=P2 转人工", "draft"),
]


def action(s):
    return next(
        (
            v
            for v in reversed(s["trace"])
            if v.startswith("guide:")
            or v in {"incident_match", "clarify", "draft", "collect"}
        ),
        "none",
    )


def run(tmp):
    from adaptive import rank, rewrite
    from toolbox import KB
    from app import make_app

    if not KB.cross:
        raise SystemExit("Set DESK_BGE_DIR and DESK_RERANK_DIR")
    prompts = json.loads(Path("paraphrases.json").read_text(encoding="utf8"))
    queries = []
    for target, items in prompts.items():
        for q in items:
            docs = rank(KB, rewrite(q))
            queries.append({"expected": target, "top": docs[0]["id"] if docs else None})
    tasks = []
    with TestClient(make_app(tmp / "state.db")) as c:
        for text, expected in CASES:
            s = (
                c.post("/team", json={"text": text})
                .raise_for_status()
                .json()["items"][0]["state"]
            )
            observed = action(s)
            ok = observed == expected
            if expected.startswith("guide:"):
                ok = (
                    ok
                    and bool(s.get("sources"))
                    and s["sources"][0]["id"] == expected.split(":")[1]
                    and s["sources"][0]["steps"] in s["reply"]
                )
            elif expected == "draft" and ok:
                data = {"session": s["session"], "request": s["draft"]["request"]}
                ids = [
                    c.post("/confirm", json=data).raise_for_status().json()["ticket"]
                    for _ in range(5)
                ]
                ok = len(set(ids)) == 1
            elif expected == "clarify" and ok:
                follow = (
                    c.post(
                        "/chat",
                        json={
                            "session": s["session"],
                            "version": 1,
                            "text": "无线投屏",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                ok = action(follow) == "guide:AV-02"
            elif expected == "collect" and ok:
                follow = (
                    c.post(
                        "/chat",
                        json={
                            "session": s["session"],
                            "version": 1,
                            "text": "位置=楼下 编号=P01",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                ok = action(follow) == "guide:PR-01"
            elif expected == "incident_match":
                ok = ok and "INC-01" in s["reply"]
            tasks.append(
                {
                    "expected": expected,
                    "selected": observed,
                    "complete": ok,
                    "trace": s["trace"],
                }
            )
    return {
        "mode": "BGE + cross-encoder, offline orchestration, synthetic API cases",
        "retrieval_hit_at_1": [
            sum(x["expected"] == x["top"] for x in queries),
            len(queries),
        ],
        "tool_policy_accuracy": [
            sum(x["expected"] == x["selected"] for x in tasks),
            len(tasks),
        ],
        "task_completion": [sum(x["complete"] for x in tasks), len(tasks)],
        "retrieval": queries,
        "tasks": tasks,
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        path = tmp / "feed.json"
        path.write_text(
            json.dumps(
                [
                    {
                        "topic": "network",
                        "location": "机房",
                        "id": "INC-01",
                        "starts": 0,
                        "ends": 4102444800,
                    }
                ]
            ),
            encoding="utf8",
        )
        with patch.dict(
            os.environ,
            {
                "DESK_LLM": "0",
                "DESK_LANGFUSE": "0",
                "DESK_PLANNER": "1",
                "DESK_DB": str(tmp / "demo.db"),
                "DESK_INCIDENTS_FILE": str(path),
            },
        ):
            result = run(tmp)
        print({k: v for k, v in result.items() if k not in {"retrieval", "tasks"}})
        print([x for x in result["tasks"] if not x["complete"]])
        Path("support-results.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
