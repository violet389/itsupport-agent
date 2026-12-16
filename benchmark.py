"""Compare rankings, including misses. No generation or external API."""

import argparse
import json
from pathlib import Path

from evaluate import CASES
from search import Search
from semantic import BGE


def measure(search, cases):
    rows = []
    for text, target in cases:
        ids = [d["id"] for d in search.lookup(text, k=3)]
        rank = ids.index(target) + 1 if target in ids else 0
        rows.append({"query": text, "expected": target, "top3": ids, "rank": rank})
    return {
        "n": len(rows),
        "hit1": sum(r["rank"] == 1 for r in rows),
        "mrr3": round(sum(1 / r["rank"] for r in rows if r["rank"]) / len(rows), 4),
        "cases": rows,
    }


def compare(folder):
    extra = json.loads(
        Path(__file__).with_name("paraphrases.json").read_text(encoding="utf-8")
    )
    encoder = BGE(folder)
    result = {}
    for name, index in [
        ("hash_rrf", Search()),
        ("bge_rrf", Search(encoder, semantic=True, rerank=False)),
        ("bge_rerank", Search(encoder, semantic=True)),
    ]:
        result[name] = {
            "original": measure(index, CASES),
            "paraphrase": measure(index, [(q, k) for k, v in extra.items() for q in v]),
        }
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder")
    p.add_argument("--out", type=Path, default=Path("retrieval-results.json"))
    args = p.parse_args()
    results = compare(args.folder)
    args.out.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for name, groups in results.items():
        for group, data in groups.items():
            print(name, group, data["hit1"], data["n"], data["mrr3"])
