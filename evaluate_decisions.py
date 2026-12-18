"""Paired synthetic API trials. No hosted inference, user DB or external tracing."""

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

SUITE = [
    (
        "打印机",
        "位置=西区 编号=HP9",
        "PR-01",
        [
            "任务发了好久不出来",
            "驱动显示脱机",
            "队列无法继续",
            "反复提示卡纸",
            "打印文档一直挂起",
        ],
    ),
    (
        "办公网",
        "位置=南区",
        "NET-01",
        [
            "重启以后还是断网",
            "WiFi 连接异常",
            "连不上网",
            "无线网一会儿就掉线",
            "没有网络",
        ],
    ),
    (
        "会议麦克风",
        "位置=北区",
        "AU-01",
        [
            "一直显示静音",
            "会议里听不到声音",
            "测试音量条不动",
            "取消静音也没有声音",
            "输入设备选不到",
        ],
    ),
    (
        "投影仪",
        "会议室=301 型号=M",
        "AV-01",
        [
            "HDMI没信号",
            "有线连接黑屏",
            "HDMI 接上没有画面",
            "视频线接入无信号",
            "不是无线投屏，是 HDMI 黑屏",
        ],
    ),
    (
        "投影仪",
        "会议室=306 型号=N",
        "AV-02",
        [
            "AirPlay无法连接",
            "无线投屏不显示",
            "无线投屏搜索不到",
            "不是HDMI，是无线投屏",
            "没有连接视频线，用的AirPlay",
        ],
    ),
    (
        "投影仪",
        "会议室=305 型号=P",
        "clarify",
        ["黑屏", "没有画面", "无法连接", "HDMI 和无线投屏都不行", "突然没反应"],
    ),
    (
        "办公网",
        "位置=东区",
        "incident",
        ["WiFi突然断开", "断网", "连不上网", "网络不通", "无法上网"],
    ),
]


def trial(c, local, text, expected, fault):
    from toolbox import KB

    real = KB.lookup
    calls = []

    def lookup(*a, **kw):
        calls.append(1)
        if fault and len(calls) == 1:
            raise RuntimeError("temporary search outage")
        return real(*a, **kw)

    def retry_once(*a, **kw):
        try:
            return lookup(*a, **kw)
        except RuntimeError:
            return lookup(*a, **kw)

    start = time.perf_counter()
    with (
        patch.object(KB, "lookup", retry_once if local == "retry" else lookup),
        patch.dict(
            os.environ, {"DESK_LOCAL_AGENT": "0" if local == "retry" else str(local)}
        ),
    ):
        # Only fail the first retrieval in the specialist, not the router.
        item = (
            c.post("/team", json={"text": text}).raise_for_status().json()["items"][0]
        )
        state = item.get("state", {})
        refs = state.get("sources", [])
        got = (
            "incident"
            if "INC-23" in state.get("reply", "")
            else refs[0]["id"]
            if refs and refs[0]["steps"] in state["reply"]
            else state.get("phase", "error")
        )
        ok = got == expected and not state.get("draft")
        history = [state]
        if expected == "clarify" and ok:
            follow = (
                c.post(
                    "/chat",
                    json={
                        "session": state["session"],
                        "version": 1,
                        "text": "无线投屏",
                    },
                )
                .raise_for_status()
                .json()
            )
            history.append(follow)
            ok = bool(follow.get("sources")) and follow["sources"][0]["id"] == "AV-02"
    return {
        "expected": expected,
        "got": got,
        "completed": ok,
        "fault_requested": fault,
        "fault_injected": bool(fault and calls),
        "elapsed_ms": round((time.perf_counter() - start) * 1000),
        "calls": sum(x.get("decision", {}).get("calls", 0) for x in history),
        "tokens": sum(x.get("decision", {}).get("tokens", 0) for x in history),
        "traces": [x.get("trace", []) for x in history],
        "fallback": any("planner_fallback" in x.get("trace", []) for x in history),
    }


EXTRA = [
    (
        "打印机",
        "位置=中庭 编号=X1",
        "PR-01",
        ["面板亮着但任务在排队", "重启后变成离线状态"],
    ),
    ("办公网", "位置=河西", "NET-01", ["可以搜到 WiFi 却上不了网", "连上就断开"]),
    (
        "会议麦克风",
        "位置=前台",
        "AU-01",
        ["远程的同事听不到我说话", "切换音频后无法说话"],
    ),
    (
        "投影仪",
        "会议室=C01 型号=Z",
        "AV-01",
        ["HDMI 切输入源还是黑的", "插上投影线颜色异常"],
    ),
    (
        "投影仪",
        "会议室=C03 型号=Z",
        "AV-02",
        ["用无线投屏找不到房间号", "AirPlay设备列表是空的"],
    ),
    ("投影仪", "会议室=C02 型号=Z", "clarify", ["演示文稿投不上去", "信号一直闪烁"]),
    ("办公网", "位置=东区", "incident", ["只有我连不上吗", "同一层的同事都断网了"]),
]


def evaluate(folder, suite=SUITE, mode="1"):
    feed = folder / "feed.json"
    feed.write_text(
        json.dumps(
            [
                {
                    "id": "INC-23",
                    "location": "东区",
                    "topic": "network",
                    "starts": 0,
                    "ends": 4102444800,
                }
            ]
        )
    )
    os.environ.update(
        DESK_INCIDENTS_FILE=str(feed),
        DESK_DB=str(folder / "tmp.db"),
        DESK_PLANNER="1",
        DESK_LLM="0",
        DESK_LANGFUSE="0",
    )
    for k in (
        "DESK_TICKETS_DIR",
        "DESK_BGE_DIR",
        "DESK_RERANK_DIR",
        "DESK_ACCESS_FILE",
        "DESK_PUBLIC_DIR",
    ):
        os.environ.pop(k, None)
    from app import make_app
    from toolbox import KB

    assert not KB.semantic
    result = {}
    for local in ("0", mode):
        with TestClient(make_app(folder / f"{local}.db")) as c:
            rows = [
                trial(
                    c,
                    local,
                    a + b + " " + fields,
                    y,
                    i == 4 and y not in ("incident", "clarify"),
                )
                for a, fields, y, phrases in suite
                for i, b in enumerate(phrases)
            ]
        stats = {
            "n": len(rows),
            "completed": sum(r["completed"] for r in rows),
            "injected": sum(r["fault_injected"] for r in rows),
            "recovered": sum(r["completed"] and r["fault_injected"] for r in rows),
            "calls": sum(r["calls"] for r in rows),
            "tokens": sum(r["tokens"] for r in rows),
            "fallback_cases": sum(r["fallback"] for r in rows),
            "p95_ms": sorted(r["elapsed_ms"] for r in rows)[-2],
        }
        print(local, stats, flush=True)
        name = {"0": "baseline", "retry": "retry", "auto": "auto"}.get(local, "local")
        result[name] = {"stats": stats, "rows": rows}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--recovery", action="store_true")
    group.add_argument("--retry", action="store_true")
    group.add_argument("--auto", action="store_true")
    args = parser.parse_args()
    mode = "retry" if args.retry else "recovery" if args.recovery else "1"
    if args.auto:
        mode = "auto"
    with tempfile.TemporaryDirectory() as root:
        out = evaluate(Path(root), mode=mode)
        out["additional"] = evaluate(Path(root), EXTRA, mode)
    if mode in ("1", "recovery") and not out["local"]["stats"]["tokens"]:
        raise SystemExit("No model response. Start llama-server first.")
    Path("decision-results.json" if mode == "1" else f"{mode}-results.json").write_text(
        json.dumps(out, indent=2) + "\n", encoding="utf-8"
    )
