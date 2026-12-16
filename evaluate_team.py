"""Offline comparison of first-turn topic coverage. No model requests or ticket writes."""

import json
import os
from pathlib import Path
from unittest.mock import patch

from team import plan, team
from workflow import agent

CASES = [
    ("投影仪黑屏；打印机离线", ["projector", "printer"]),
    ("WiFi 断网，同时麦克风没声音", ["network", "audio"]),
    ("申请安装 Visio；打印机卡纸；投影仪黑屏", ["software", "printer", "projector"]),
    ("麦克风没声音；申请安装 Excel；WiFi 断网", ["audio", "software", "network"]),
    (
        "打印机离线 位置=西楼 编号=P01；打印机卡纸 位置=北楼 编号=P02",
        ["printer", "printer"],
    ),
    (
        "投影仪黑屏；WiFi 断网；打印机离线；麦克风没声音",
        ["projector", "network", "printer", "audio"],
    ),
    ("耳机听不到", ["audio"]),
    ("无线投屏搜不到", ["projector"]),
    ("投影仪黑屏打印机离线", [None]),
    ("天气怎么样；打印机离线", [None, "printer"]),
    ("话筒没反应；WiFi 连不上；投影仪黑屏", ["audio", "network", "projector"]),
    ("办公室断网且打印机离线", [None]),
    ("会议室外接屏幕不亮；文件卡在队列里", ["projector", "printer"]),
    ("蓝牙耳机听不到；想装 Visio", ["audio", "software"]),
]


def evaluate():
    rows = []
    with patch.dict(os.environ, {"DESK_LLM": "0"}):
        for text, expected in CASES:
            single = agent.invoke({"text": text})
            items = team.invoke({"text": text}, {"max_concurrency": 4})["results"]
            rows.append(
                {
                    "query": text,
                    "expected": expected,
                    "single": [single.get("topic")],
                    "split_single": [
                        agent.invoke({"text": j.text}).get("topic") for j in plan(text)
                    ],
                    "team": [
                        i["state"]["topic"] if "state" in i else None for i in items
                    ],
                    "actions": [
                        i["error"] if "error" in i else i["state"]["phase"]
                        for i in items
                    ],
                }
            )
    return {
        "cases": len(rows),
        "single_exact": sum(r["single"] == r["expected"] for r in rows),
        "split_single_exact": sum(r["split_single"] == r["expected"] for r in rows),
        "team_exact": sum(
            r["team"] == r["expected"]
            and all(a not in {"rejected", "unavailable"} for a in r["actions"])
            for r in rows
        ),
        "rows": rows,
    }


if __name__ == "__main__":
    result = evaluate()
    Path("team-results.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print({k: v for k, v in result.items() if k != "rows"})
