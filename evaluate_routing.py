"""Compare fixed keyword, paired symptom and optional semantic dispatch policies."""

import argparse
import json
import re
from pathlib import Path
from unittest.mock import patch

import routing
from routing import MARKERS, classify
from search import Search

CONTROLS = [
    "今天午餐吃什么",
    "申请年假",
    "帮忙订会议室",
    "会议室门锁坏了",
    "食堂排队太久",
    "申请报销",
    "快递几点到",
    "如何预订车票",
    "门禁卡丢失",
    "帮我提交出差申请",
    "队列是什么",
    "今天开会吗",
    "我要申请办公桌",
    "开通员工权限",
    "申请续期",
    "申请安装空调",
]
MIXED = [
    "投影仪黑屏且打印机卡纸",
    "耳机和 WiFi 都坏了",
    "打印机离线还要安装 Excel",
    "话筒没声音且断网",
]


def legacy(text):
    matches = [
        topic for topic, pattern in MARKERS.items() if re.search(pattern, text, re.I)
    ]
    return matches[0] if len(matches) == 1 else None


def measure(name, fn, cases):
    rows = [
        {"query": text, "expected": topic, "assigned": fn(text)}
        for text, topic in cases
    ]
    known = [r for r in rows if r["expected"]]
    return {
        "policy": name,
        "in_scope": len(known),
        "correct": sum(r["expected"] == r["assigned"] for r in known),
        "wrong_domain": sum(
            r["assigned"] is not None and r["assigned"] != r["expected"] for r in known
        ),
        "abstained": sum(r["assigned"] is None for r in known),
        "controls": len(rows) - len(known),
        "false_routes": sum(
            r["assigned"] is not None and r["expected"] is None for r in rows
        ),
        "rows": rows,
    }


def compare(folder=None, challenge=False):
    index = Search()
    phrases = json.loads(
        Path(__file__).with_name("paraphrases.json").read_text(encoding="utf-8")
    )
    cases = [(text, doc["topic"]) for doc in index.docs for text in phrases[doc["id"]]]
    cases.extend((text, None) for text in CONTROLS + MIXED)
    if challenge:
        cases = json.loads(
            Path(__file__)
            .with_name("routing-challenge.json")
            .read_text(encoding="utf-8")
        )
    results = [measure("keyword", legacy, cases)]
    with patch.object(routing, "KB", index):
        results.append(measure("paired", lambda q: classify(q).topic, cases))
    if folder:
        from semantic import BGE

        with patch.object(routing, "KB", Search(BGE(folder), semantic=True)):
            if challenge:
                results.append(
                    measure(
                        "before_guard",
                        lambda q: classify(q, guarded=False).topic,
                        cases,
                    )
                )
            results.append(measure("paired_bge", lambda q: classify(q).topic, cases))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bge")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--challenge", action="store_true")
    args = parser.parse_args()
    results = compare(args.bge, args.challenge)
    for row in results:
        print({k: v for k, v in row.items() if k != "rows"})
    if args.out:
        args.out.write_text(
            json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
