"""A small, intentionally inspectable, in-domain retrieval check."""

import json

from workflow import KB

CASES = [
    ("HDMI 无信号", "AV-01"),
    ("大屏黑屏", "AV-01"),
    ("会议室无线投影搜不到", "AV-02"),
    ("AirPlay 找不到", "AV-02"),
    ("打印队列卡住了", "PR-01"),
    ("打印机离线了", "PR-01"),
    ("想安装 Visio", "SW-01"),
    ("申请 Excel 许可证", "SW-01"),
    ("WiFi 无法上网", "NET-01"),
    ("办公网断网", "NET-01"),
    ("开会麦克风没有声音", "AU-01"),
    ("耳机听不到", "AU-01"),
]
if __name__ == "__main__":
    rows = []
    for text, expected in CASES:
        results = [item["id"] for item in KB.lookup(text)]
        rows.append({"query": text, "expected": expected, "retrieved": results})
    print(
        json.dumps(
            {
                "cases": rows,
                "top1": sum(r["expected"] in r["retrieved"][:1] for r in rows),
                "top2": sum(r["expected"] in r["retrieved"] for r in rows),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
