"""Query/document cross-attention and bounded evidence recovery."""

from pathlib import Path
import hashlib
import re
import math


BASE = "https://huggingface.co/Xenova/bge-reranker-base/resolve/280bcc27a84e0b898c251e06fddb25171bd9b101/"
FILES = {
    "tokenizer.json": "48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c",
    "onnx/model_quantized.onnx": "dd98f3e67837d23210a6b7550c08cced4f61845b940ac45be3565840a10f3244",
}


def verified(key, data):
    if hashlib.sha256(data).hexdigest() != FILES[key]:
        raise ValueError("unexpected reranker file")
    return data


class CrossEncoder:
    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        def read(name):
            return verified(name, (Path(folder) / Path(name).name).read_bytes())

        self.tok = Tokenizer.from_str(read("tokenizer.json").decode())
        self.tok.enable_truncation(max_length=192)
        self.tok.enable_padding(pad_id=1, pad_token="<pad>")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            read("onnx/model_quantized.onnx"), opts, providers=["CPUExecutionProvider"]
        )

    def __call__(self, query, docs):
        import numpy as np

        rows = self.tok.encode_batch(
            [
                (query, doc["title"] + " " + doc["keywords"] + " " + doc["steps"])
                for doc in docs
            ]
        )
        inputs = {
            "input_ids": np.array([r.ids for r in rows], dtype=np.int64),
            "attention_mask": np.array(
                [r.attention_mask for r in rows], dtype=np.int64
            ),
        }
        return self.session.run(["logits"], inputs)[0].reshape(-1).tolist()


def rewrite(q, topic=None):
    from routing import hints, projection

    clean = re.sub(
        r"(位置|会议室|型号|编号|用途)\s*[:：=]\s*[^\s，。；]+", "", q
    ).strip()
    count, mode = projection(clean)
    if count and topic in (None, "projector"):
        if not mode:
            return clean or q
        cue = "HDMI 无信号" if mode == "AV-01" else "无线投屏 搜不到"
        return f"{clean} {cue}"
    matches = {c for t, c in hints(clean) if not topic or t == topic}
    return (
        (clean + " " + next(iter(matches))).strip() if len(matches) == 1 else clean or q
    )


def rank(kb, q, topic=None):
    from routing import projection

    docs = kb.lookup(q, topic, k=6)
    # A confirmed connection mode rules out the other mode, even on close logits.
    _, mode = projection(q)
    if mode:
        docs = [d for d in docs if d["id"] not in {"AV-01", "AV-02"} or d["id"] == mode]
    if not docs or not kb.cross:
        return docs
    logits = kb.cross(q, docs)
    if len(logits) != len(docs) or not all(math.isfinite(x) for x in logits):
        raise ValueError("invalid relevance")
    for d, x in zip(docs, logits):
        d["logit"] = round(x, 4)
        d["relevance"] = round(
            0.65 / (1 + math.exp(-max(-30, min(30, x)))) + 0.35 * d["score"], 5
        )
    return sorted(docs, key=lambda d: -d["relevance"])


def evidence(kb, query, topic, preferred, seen, trace):
    q = rewrite(query, topic)
    if q != query:
        trace.append("rewrite")
    for attempt in range(2):
        if attempt:
            trace.append("refine")
            cue = {
                "printer": "打印机 队列",
                "network": "办公网 连接",
                "audio": "会议 麦克风",
                "projector": "HDMI"
                if preferred == "AV-01"
                else "无线投屏"
                if preferred
                else "投影仪",
            }.get(topic, "")
            q = (query + " " + cue)[:900]
        docs = [
            d
            for d in rank(kb, q, topic)
            if d["id"] not in seen and (not preferred or d["id"] == preferred)
        ]
        trace.append("cross_rank")
        if (
            docs
            and docs[0]["relevance"] >= 0.36
            and (len(docs) == 1 or docs[0]["relevance"] - docs[1]["relevance"] >= 0.04)
        ):
            if topic != "projector" or preferred:
                return docs[:1]
        if topic == "projector" and not preferred:
            break
    trace.append("low_evidence")
    return []


if __name__ == "__main__":
    import argparse
    import urllib.request

    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    out = parser.parse_args().folder
    out.mkdir(parents=True, exist_ok=True)
    for k in FILES:
        with urllib.request.urlopen(BASE + k, timeout=180) as response:
            (out / Path(k).name).write_bytes(verified(k, response.read()))
