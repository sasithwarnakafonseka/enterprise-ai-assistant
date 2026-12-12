"""Vector store backends with identical hybrid-scoring semantics.

hybrid_score = alpha * dense_cosine + (1 - alpha) * sparse_bm25_cosine

* PineconeHybridStore: one serverless index (metric=dotproduct, required for
  sparse-dense), one namespace per access level. The convex combination is done
  by scaling the query vectors (Pinecone's recommended hybrid pattern).
* LocalHybridStore: in-process numpy implementation of the same maths. Used
  for offline runs and automatically as the fallback when Pinecone fails.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from app.core import chaos
from app.core.config import get_settings
from app.core.errors import VectorStoreError
from app.core.logging import get_logger
from app.retrieval.documents import Chunk
from app.retrieval.sparse import sparse_dot

log = get_logger(__name__)


@dataclass
class Hit:
    id: str
    text: str
    metadata: dict
    score: float
    dense_score: float | None = None
    sparse_score: float | None = None
    rerank_score: float | None = None
    backend: str = ""
    namespace: str = ""
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- filtering
def matches_filter(meta: dict, flt: dict | None) -> bool:
    """Evaluate the subset of Pinecone's filter language we use."""
    if not flt:
        return True
    for key, cond in flt.items():
        if key == "$and":
            if not all(matches_filter(meta, c) for c in cond):
                return False
            continue
        if key == "$or":
            if not any(matches_filter(meta, c) for c in cond):
                return False
            continue
        val = meta.get(key)
        if not isinstance(cond, dict):
            cond = {"$eq": cond}
        for op, target in cond.items():
            vals = val if isinstance(val, list) else [val]
            ok = {
                "$eq": lambda: target in vals,
                "$ne": lambda: target not in vals,
                "$in": lambda: any(v in target for v in vals),
                "$nin": lambda: not any(v in target for v in vals),
                "$gte": lambda: val is not None and val >= target,
                "$gt": lambda: val is not None and val > target,
                "$lte": lambda: val is not None and val <= target,
                "$lt": lambda: val is not None and val < target,
            }.get(op, lambda: False)()
            if not ok:
                return False
    return True


# ---------------------------------------------------------------- local store
class LocalHybridStore:
    backend = "local"

    def __init__(self, path: Path):
        self.path = path
        self.records: list[dict] = []
        self.dense: np.ndarray | None = None

    def build(self, chunks: list[Chunk], dense: list[list[float]], sparse: list[dict]) -> None:
        self.records = [{"id": c.id, "text": c.text, "metadata": c.metadata, "sparse": s}
                        for c, s in zip(chunks, sparse)]
        self.dense = np.asarray(dense, dtype=np.float32)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"records": self.records, "dense": self.dense.tolist()}))

    def load(self) -> bool:
        if not self.path.exists():
            return False
        data = json.loads(self.path.read_text())
        self.records, self.dense = data["records"], np.asarray(data["dense"], dtype=np.float32)
        return True

    @property
    def ready(self) -> bool:
        return self.dense is not None and len(self.records) > 0

    async def query(self, dense: list[float], sparse: dict, *, namespace: str, top_k: int,
                    flt: dict | None, alpha: float) -> list[Hit]:
        if not self.ready:
            raise VectorStoreError("local index not built; run scripts/ingest.py")
        q = np.asarray(dense, dtype=np.float32)
        dense_scores = self.dense @ q
        hits: list[Hit] = []
        for i, rec in enumerate(self.records):
            meta = rec["metadata"]
            if meta.get("access_level") != namespace or not matches_filter(meta, flt):
                continue
            d = float(dense_scores[i])
            s = sparse_dot(sparse, rec["sparse"])
            hits.append(Hit(id=rec["id"], text=rec["text"], metadata=meta,
                            score=alpha * d + (1 - alpha) * s, dense_score=d, sparse_score=s,
                            backend=self.backend, namespace=namespace))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    def all_records(self, namespaces: list[str]) -> list[dict]:
        return [r for r in self.records if r["metadata"].get("access_level") in namespaces]


# ---------------------------------------------------------------- pinecone
class PineconeHybridStore:
    backend = "pinecone"

    def __init__(self, api_key: str, index_name: str, dimension: int):
        from pinecone import Pinecone

        self.pc = Pinecone(api_key=api_key)
        self.index_name, self.dimension = index_name, dimension
        self._index = None

    def ensure_index(self) -> bool:
        """Create the index if missing. Returns True when it was just created (empty)."""
        from pinecone import ServerlessSpec

        s = get_settings()
        if self.pc.has_index(self.index_name):
            return False
        log.info("pinecone.create_index", name=self.index_name, dimension=self.dimension)
        self.pc.create_index(name=self.index_name, dimension=self.dimension, metric="dotproduct",
                             spec=ServerlessSpec(cloud=s.pinecone_cloud, region=s.pinecone_region))
        return True

    def delete_ids(self, by_namespace: dict[str, list[str]]) -> int:
        n = 0
        for ns, ids in by_namespace.items():
            for i in range(0, len(ids), 500):
                self.index.delete(ids=ids[i:i + 500], namespace=ns)
                n += len(ids[i:i + 500])
        return n

    @property
    def index(self):
        if self._index is None:
            self._index = self.pc.Index(self.index_name)
        return self._index

    def batches(self, chunks: list[Chunk], dense: list[list[float]], sparse: list[dict]) -> list[tuple[str, list]]:
        by_ns: dict[str, list[dict]] = {}
        for c, d, s in zip(chunks, dense, sparse):
            meta = {k: v for k, v in c.metadata.items() if v is not None}
            meta["text"] = c.text[:3500]
            vec = {"id": c.id, "values": d, "metadata": meta}
            if s["indices"]:
                vec["sparse_values"] = s
            by_ns.setdefault(c.metadata["access_level"], []).append(vec)
        return [(ns, v[i:i + 50]) for ns, v in by_ns.items() for i in range(0, len(v), 50)]

    def upsert_batch(self, namespace: str, vectors: list) -> int:
        self.index.upsert(vectors=vectors, namespace=namespace)
        return len(vectors)

    def upsert(self, chunks: list[Chunk], dense: list[list[float]], sparse: list[dict]) -> None:
        by_ns: dict[str, list[dict]] = {}
        for c, d, s in zip(chunks, dense, sparse):
            meta = {k: v for k, v in c.metadata.items() if v is not None}
            meta["text"] = c.text[:3500]
            vec = {"id": c.id, "values": d, "metadata": meta}
            if s["indices"]:
                vec["sparse_values"] = s
            by_ns.setdefault(c.metadata["access_level"], []).append(vec)
        from concurrent.futures import ThreadPoolExecutor

        batches = [(ns, vectors[i:i + 50]) for ns, vectors in by_ns.items() for i in range(0, len(vectors), 50)]
        with ThreadPoolExecutor(max_workers=4) as pool:  # parallel batches: upload time is mostly network latency
            list(pool.map(lambda b: self.index.upsert(vectors=b[1], namespace=b[0]), batches))
        for ns, vectors in by_ns.items():
            log.info("pinecone.upsert", namespace=ns, count=len(vectors))

    def delete_documents(self, doc_ids: list[str]) -> int:
        """Remove every chunk of the given documents (ids are '<doc_id>#<section>')."""
        from app.security.rbac import ACCESS_LEVELS

        removed = 0
        for ns in ACCESS_LEVELS:
            for doc_id in doc_ids:
                for page in self.index.list(prefix=f"{doc_id}#", namespace=ns):
                    ids = list(page)
                    if ids:
                        self.index.delete(ids=ids, namespace=ns)
                        removed += len(ids)
        return removed

    def _query(self, dense, sparse, namespace, top_k, flt, alpha):
        kwargs = dict(vector=[v * alpha for v in dense], top_k=top_k, namespace=namespace,
                      include_metadata=True)
        if sparse["indices"]:
            kwargs["sparse_vector"] = {"indices": sparse["indices"],
                                       "values": [v * (1 - alpha) for v in sparse["values"]]}
        if flt:
            kwargs["filter"] = flt
        return self.index.query(**kwargs)

    async def query(self, dense: list[float], sparse: dict, *, namespace: str, top_k: int,
                    flt: dict | None, alpha: float) -> list[Hit]:
        if chaos.is_active("vector_db"):
            raise VectorStoreError("simulated Pinecone outage (chaos mode)")
        try:
            res = await asyncio.wait_for(
                asyncio.to_thread(self._query, dense, sparse, namespace, top_k, flt, alpha), timeout=10)
        except Exception as exc:  # network, auth, timeout, 5xx ...
            raise VectorStoreError(f"pinecone query failed: {exc}") from exc
        hits = []
        for m in res.matches or []:
            meta = dict(m.metadata or {})
            text = meta.pop("text", "")
            hits.append(Hit(id=m.id, text=text, metadata=meta, score=float(m.score),
                            backend=self.backend, namespace=namespace))
        return hits
