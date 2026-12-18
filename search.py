"""Chinese lexical search + exact FAISS retrieval. The default encoder is lexical."""

import hashlib
import json
import re
from pathlib import Path

import faiss
import numpy as np
from rank_bm25 import BM25Okapi


def tokens(text):
    result = []
    for word in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text.lower()):
        if word.isascii():
            result.append(word)
        else:
            result.extend(word)
            result.extend(a + b for a, b in zip(word, word[1:]))
    return result


def encode(batch):
    matrix = np.zeros((len(batch), 2048), dtype=np.float32)
    for row, text in enumerate(batch):
        for token in tokens(text):
            slot = (
                int.from_bytes(
                    hashlib.blake2s(token.encode(), digest_size=4).digest(), "big"
                )
                % 2048
            )
            matrix[row, slot] += 1 if len(token) == 1 else 2
    return matrix


class Search:
    def __init__(self, encoder=encode, *, semantic=False, rerank=True):
        self.cross = None
        self.semantic = semantic
        self.rerank = semantic and rerank
        self.docs = json.loads(
            Path(__file__).with_name("kb.json").read_text(encoding="utf-8")
        )
        texts = [r["title"] + " " + r["keywords"] for r in self.docs]
        self.bm = BM25Okapi([tokens(t) for t in texts])
        self.encoder = encoder
        vectors = self.vectors(texts)
        self.index = faiss.IndexFlatIP(vectors.shape[1])
        self.index.add(vectors)

    def vectors(self, batch):
        m = np.ascontiguousarray(self.encoder(batch), dtype="float32")
        faiss.normalize_L2(m)
        return m

    def topic_similarities(self, query):
        """Best cosine per service, including competitors below retrieval cutoffs."""
        similarities, indices = self.index.search(self.vectors([query]), len(self.docs))
        best = {}
        for i, score in zip(indices[0], similarities[0]):
            best.setdefault(self.docs[i]["topic"], float(score))
        return [{"topic": k, "cosine": round(v, 5)} for k, v in best.items()]

    def lookup(self, q, topic=None, k=2):
        lexical = self.bm.get_scores(tokens(q))
        sim, idx = self.index.search(self.vectors([q]), len(self.docs))
        scores = {}
        for order in (np.argsort(-lexical), idx[0]):
            for rank, i in enumerate(order):
                scores[i] = scores.get(i, 0) + 1 / (10 + rank)
        similarities = dict(zip(idx[0], sim[0]))
        # Normalize RRF by its theoretical maximum. A separate cosine term
        # preserves the strength of the semantic match when BM25 is sparse.
        if self.rerank:
            scores = {
                i: 0.8 * float(similarities[i]) + 0.2 * score / 0.2
                for i, score in scores.items()
            }
        ranked = sorted(scores, key=lambda i: -scores[i])
        if self.semantic and max(similarities.values()) < 0.48 and not lexical.any():
            return []
        return [
            dict(
                self.docs[i],
                score=round(scores[i], 5),
                **(
                    {"cosine": round(float(similarities[i]), 5)}
                    if self.semantic
                    else {}
                ),
            )
            for i in ranked
            if (not topic or self.docs[i]["topic"] == topic)
            and (lexical[i] > 0 or similarities[i] > (0.48 if self.semantic else 0.16))
        ][:k]
