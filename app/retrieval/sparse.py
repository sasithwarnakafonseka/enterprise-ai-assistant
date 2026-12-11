"""BM25 sparse encoder producing Pinecone-compatible sparse vectors.

Document side carries the BM25 term weighting (idf * saturated tf, length
normalised); query side is a unit vector over the query terms. Both sides are
L2-normalised so their dot product lies in [0, 1] and can be combined linearly
with the dense cosine score (see hybrid.py).
"""
from __future__ import annotations

import json
import math
import re
import zlib
from collections import Counter
from pathlib import Path

STOPWORDS = set("""a an and are as at be by for from has have in is it its of on or that the this to was were
will with what which who how why when where all any can do does did i me my we our you your their them they
about into over than then there these those also not no yes per""".split())

TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _stem(tok: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(tok) > 4 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for raw in TOKEN_RE.findall(text.lower()):
        if "-" in raw:  # keep identifiers like inc-2026-072 AND their parts
            out.append(raw)
            out.extend(p for p in raw.split("-") if p not in STOPWORDS)
        elif raw not in STOPWORDS:
            out.append(_stem(raw))
    return out


def term_index(term: str) -> int:
    return zlib.crc32(term.encode())  # stable uint32 index for Pinecone


def _normalise(d: dict[int, float]) -> dict[str, list]:
    norm = math.sqrt(sum(v * v for v in d.values())) or 1.0
    items = sorted(d.items())
    return {"indices": [i for i, _ in items], "values": [v / norm for _, v in items]}


class BM25Encoder:
    def __init__(self, k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.idf: dict[str, float] = {}
        self.avgdl = 1.0

    def fit(self, texts: list[str]) -> "BM25Encoder":
        n = len(texts)
        df: Counter = Counter()
        total = 0
        for t in texts:
            toks = tokenize(t)
            total += len(toks)
            df.update(set(toks))
        self.avgdl = total / max(n, 1)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        return self

    def encode_document(self, text: str) -> dict[str, list]:
        toks = tokenize(text)
        tf = Counter(toks)
        dl = len(toks)
        weights: dict[int, float] = {}
        for term, f in tf.items():
            idf = self.idf.get(term, 0.0)
            if idf <= 0:
                continue
            w = idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            weights[term_index(term)] = weights.get(term_index(term), 0.0) + w
        return _normalise(weights)

    def encode_query(self, text: str) -> dict[str, list]:
        weights = {term_index(t): 1.0 for t in set(tokenize(text)) if t in self.idf}
        return _normalise(weights)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"k1": self.k1, "b": self.b, "avgdl": self.avgdl, "idf": self.idf}))

    @classmethod
    def load(cls, path: Path) -> "BM25Encoder":
        data = json.loads(path.read_text())
        enc = cls(data["k1"], data["b"])
        enc.avgdl, enc.idf = data["avgdl"], data["idf"]
        return enc


def sparse_dot(a: dict[str, list], b: dict[str, list]) -> float:
    bm = dict(zip(b["indices"], b["values"]))
    return sum(v * bm.get(i, 0.0) for i, v in zip(a["indices"], a["values"]))
