"""Pinned, offline case retrieval and chronological risk estimation."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import urllib.request
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_pipeline

BASE = "https://raw.githubusercontent.com/taolei87/askubuntu/4d0a9169ef0bfa4c93ff1aa9f25bc426a7fa559e/"
UCI = "https://archive.ics.uci.edu/static/public/498/incident+management+process+enriched+event+log.zip"
CORPUS = "text_tokenized.txt.gz"
DIGESTS = {
    CORPUS: "f4af6d14f91727d822cfd0ef847591fa8be72efb2c467e6ff1e828e93fa11920",
    "test.txt": "5d659c24836bd8ad0a486d353386f1ca3780191e2df6abd58accbfcbb726c4ad",
    "incidents.zip": "6294e29a311647306bfdfc85783f7df66517c197b9cd49aa5ee36ba9c525d1d6",
}


def verified(folder, name):
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != DIGESTS[name]:
        raise ValueError(f"Bad checksum {name}")
    return path


def download(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in DIGESTS.items():
        dest = folder / name
        if not dest.exists():
            with urllib.request.urlopen(
                UCI if name == "incidents.zip" else BASE + name, timeout=120
            ) as response:
                data = response.read(60_000_000)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(name)
            with dest.open("xb") as f:
                f.write(data)
        verified(folder, name)


def build(folder, target):
    # Build away from serving connections. No question body is served as advice.
    tmp = target.with_suffix(".building.db")
    with tmp.open("xb"):
        pass
    with closing(sqlite3.connect(tmp)) as c, c:
        c.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(title,body,tokenize='porter unicode61')"
        )
        with gzip.open(verified(folder, CORPUS), "rt", encoding="utf8") as f:
            c.executemany(
                "INSERT INTO docs(rowid,title,body) VALUES(?,?,?)",
                (line.rstrip("\n").split("\t", 2) for line in f),
            )
        c.execute("INSERT INTO docs(docs) VALUES('optimize')")
    os.replace(tmp, target)


STOP = {
    "a",
    "an",
    "for",
    "from",
    "in",
    "my",
    "when",
    "why",
    "what",
    "do",
    "does",
    "after",
    "can",
    "to",
    "how",
    "the",
    "is",
    "it",
    "and",
    "of",
    "with",
    "on",
    "ubuntu",
    "i",
    "this",
    "or",
    "at",
    "are",
}


def terms(text):
    return [t for t in re.findall("[a-z0-9]{2,40}", text.lower()) if t not in STOP]


def similarity(q, title):
    a, b = set(terms(q)), set(terms(title))
    return 2 * len(a & b) / max(1, len(a) + len(b))


def rerank(q, pairs):
    # Combine title overlap and original BM25 position, without any relevance labels.
    scored = [(similarity(q, t) + 3 / (5 + i), key) for i, (key, t) in enumerate(pairs)]
    return [key for _, key in sorted(scored, key=lambda x: -x[0])]


def search(c, q, exclude=0):
    words = list(dict.fromkeys(terms(q)))[:10]
    if not words:
        return []
    expr = " OR ".join('"' + w + '"' for w in words)
    return c.execute(
        "SELECT rowid,title FROM docs WHERE docs MATCH ? AND rowid<>? ORDER BY bm25(docs,4,1),rowid LIMIT 20",
        (expr, exclude),
    ).fetchall()


def related(index, query):
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as c:
        hits = search(c, query)
        return [
            {"source": "Ask Ubuntu", "url": f"https://askubuntu.com/questions/{key}"}
            for key in rerank(query, hits)[:3]
            if similarity(query, dict(hits)[key]) > 0
        ]


def benchmark(folder, index):
    data = verified(folder, "test.txt").read_text("utf8").splitlines()
    rows = []
    with closing(sqlite3.connect(index)) as c:
        n = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        for line in data:
            q, pos, candidates, scores = line.split("\t")
            gold = set(map(int, pos.split()))
            if not gold:
                continue

            def title(idx):
                return c.execute(
                    "SELECT title FROM docs WHERE rowid=?", (idx,)
                ).fetchone()[0]

            text = title(q)
            pool = [(i, title(i)) for i in map(int, candidates.split())]
            full = search(c, text, int(q))
            order = sorted(zip(map(float, scores.split()), pool), key=lambda x: -x[0])
            rankings = {
                "published_bm25": [k for _, (k, _) in order],
                "pool_rerank": rerank(text, [item for _, item in order]),
                "full_fts": [k for k, _ in full],
                "full_rerank": rerank(text, full),
                "served": [
                    k
                    for k in rerank(text, full)[:3]
                    if similarity(text, dict(full)[k]) > 0
                ],
            }
            rows.append(
                {
                    name: next((i for i, key in enumerate(ids, 1) if key in gold), 0)
                    for name, ids in rankings.items()
                }
            )
    metrics = {}
    for name in rows[0]:
        ranks = [r[name] for r in rows]
        metrics[name] = {
            "hit1": ranks.count(1),
            "hit3": sum(0 < r <= 3 for r in ranks),
            "mrr3": round(sum(1 / r for r in ranks if 0 < r <= 3) / len(rows), 5),
        }
    return {
        "corpus": n,
        "queries": len(data),
        "judged_positive": len(rows),
        "metrics": metrics,
        "ranks": rows,
    }


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category: str = Field(min_length=1, max_length=60)
    subcategory: str = Field(min_length=1, max_length=60)
    contact_type: str = Field(min_length=1, max_length=60)
    impact: str = Field(min_length=1, max_length=60)
    urgency: str = Field(min_length=1, max_length=60)
    assignment_group: str = Field(min_length=1, max_length=60)


def timestamp(text):
    return datetime.strptime(text, "%d/%m/%Y %H:%M")


def split(folder):
    groups = {}
    with (
        zipfile.ZipFile(verified(folder, "incidents.zip")) as z,
        z.open("incident_event_log.csv") as f,
    ):
        for row in csv.DictReader(io.TextIOWrapper(f, encoding="utf8")):
            if row["sys_updated_at"] == "?":
                continue
            k = row["number"]
            seq = (timestamp(row["sys_updated_at"]), int(row["sys_mod_count"]))
            count = int(row["reassignment_count"])
            if k not in groups:
                groups[k] = [seq, row, count, seq]
            item = groups[k]
            if seq < item[0]:
                item[:2] = [seq, row]
            item[2] = max(item[2], count)
            item[3] = max(item[3], seq)
    samples = []
    for first, row, count, last in groups.values():
        if (
            row["closed_at"] == "?"
            or row["incident_state"] in {"Resolved", "Closed", "Canceled"}
            or int(row["reassignment_count"]) != 0
        ):
            continue
        features = {k: row[k] for k in Context.model_fields}
        samples.append(
            (
                first[0],
                max(last[0], timestamp(row["closed_at"])),
                features,
                int(count > 0),
            )
        )
    samples.sort(key=lambda x: x[0])
    cutoff = samples[int(len(samples) * 0.8)][0]
    train = [r for r in samples if r[0] < cutoff and r[1] < cutoff]
    test = [r for r in samples if r[0] >= cutoff]
    return len(groups), cutoff, train, test


def risk(folder):
    total, cutoff, train, test = split(folder)
    model = make_pipeline(
        DictVectorizer(),
        LogisticRegression(solver="liblinear", random_state=42, max_iter=300),
    )
    model.fit([r[2] for r in train], [r[3] for r in train])
    threshold = float(
        np.quantile(model.predict_proba([r[2] for r in train])[:, 1], 0.8)
    )
    p = model.predict_proba([r[2] for r in test])[:, 1]
    y = np.asarray([r[3] for r in test])
    mask = p >= threshold

    def known(fields):
        return all(
            f"{k}={v}" in model[0].vocabulary_ and v != "?" for k, v in fields.items()
        )

    supported = np.array([known(r[2]) for r in test])
    selected = mask & supported
    info = {
        "incidents": total,
        "cutoff": str(cutoff),
        "train": len(train),
        "test": len(y),
        "positive": int(y.sum()),
        "base_rate": round(float(y.mean()), 5),
        "auroc": round(float(roc_auc_score(y, p)), 5),
        "average_precision": round(float(average_precision_score(y, p)), 5),
        "flagged": int(mask.sum()),
        "flagged_positive": int(y[mask].sum()),
        "threshold": round(threshold, 6),
        "api_unknown": int((~supported).sum()),
        "api_flagged": int(selected.sum()),
        "api_flagged_positive": int(y[selected].sum()),
        "api_recall": round(float(y[selected].sum() / y.sum()), 5),
    }

    def assess(ctx):
        fields = ctx.model_dump()
        if not known(fields):
            return {"advice": "unknown", "score": None}
        prob = float(model.predict_proba([fields])[0, 1])
        return {
            "advice": "review" if prob >= threshold else "standard",
            "score": round(prob, 5),
        }

    return assess, info


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    index = args.folder / "questions.db"
    if args.download:
        download(args.folder)
    if args.build:
        build(args.folder, index)
    _, report = risk(args.folder)
    print(report, flush=True)
    result = benchmark(args.folder, index)
    print({k: v for k, v in result.items() if k != "ranks"})
    Path("public-results.json").write_text(
        json.dumps({"risk": report, "askubuntu": result}, indent=2) + "\n",
        encoding="utf8",
    )
