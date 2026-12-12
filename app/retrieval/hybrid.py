"""Hybrid retrieval service: the single entry point used by agents and tools.

Flow:  role -> allowed namespaces -> (dense + sparse query encodings)
       -> concurrent per-namespace queries (asyncio.gather)
       -> merge -> rerank -> retrieved-content sanitisation -> attribution

Failure handling: a Pinecone error switches this call to the local hybrid index
(same scoring) and marks the result `degraded`, so the answer still arrives and
the UI / trace show exactly why quality may differ.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from functools import lru_cache

from langsmith import traceable

from app.core import chaos
from app.core.config import get_settings
from app.core.errors import VectorStoreError
from app.core.events import emit
from app.core.logging import get_logger
from app.retrieval.documents import catalog, load_corpus
from app.retrieval.embeddings import HashingEmbedder, get_embedder
from app.retrieval.rerank import Reranker
from app.retrieval.sparse import BM25Encoder
from app.retrieval.stores import Hit, LocalHybridStore, PineconeHybridStore
from app.security.content_guard import sanitize_retrieved
from app.security.knowledge import scope_for

log = get_logger(__name__)


@dataclass
class RetrievalResult:
    hits: list[Hit]
    backend: str
    reranker: str
    namespaces: list[str]
    degraded: bool = False
    notes: list[str] = field(default_factory=list)


class HybridRetriever:
    def __init__(self):
        s = self.settings = get_settings()
        self.bm25_path = s.index_dir / "bm25.json"
        self.local = LocalHybridStore(s.index_dir / "local_index.json")
        self.local_embedder = HashingEmbedder()
        if not (self.bm25_path.exists() and self.local.load()):
            self._build_local()
        self.bm25 = BM25Encoder.load(self.bm25_path)
        self.embedder = get_embedder()
        self.remote = None
        if s.vector_backend == "pinecone" and s.pinecone_api_key:
            self.remote = PineconeHybridStore(s.pinecone_api_key, s.pinecone_index, self.embedder.dimension)
        self.reranker = Reranker()
        self._catalog = catalog(load_corpus())

    def _build_local(self) -> None:
        """Self-healing: build the local index from documents if it is missing."""
        chunks = load_corpus()
        bm25 = BM25Encoder().fit([c.text for c in chunks])
        bm25.save(self.bm25_path)
        dense = [self.local_embedder._vec(c.text) for c in chunks]
        self.local.build(chunks, dense, [bm25.encode_document(c.text) for c in chunks])
        log.info("local_index.built", chunks=len(chunks))

    def catalog_for(self, subject) -> list[dict]:
        """subject: role or user dict. Only documents inside the caller's knowledge scope."""
        scope = scope_for(subject)
        return [d for d in self._catalog if scope.allows(d)]

    async def warm_up(self) -> None:
        """Open the connections to the vector database once at start-up, so the first user does not pay for it."""
        if self.remote is None:
            return
        t0 = time.perf_counter()
        try:
            await self.search("warm up", "viewer", top_k=1)
            log.info("retrieval.warm_up", ms=int((time.perf_counter() - t0) * 1000))
        except Exception as exc:  # never block start-up; the first real search will retry
            log.warning("retrieval.warm_up_failed", error=type(exc).__name__)

    @traceable(run_type="retriever", name="hybrid_search")
    async def search(self, query: str, subject, *, filters: dict | None = None, top_k: int | None = None,
                     rerank: bool = True) -> RetrievalResult:
        """subject: a role, or the user dict (carries the account's knowledge scope)."""
        s = self.settings
        top_k = top_k or s.top_k
        scope = scope_for(subject)
        namespaces = list(scope.levels)
        query = re.sub(r"\[REDACTED:[a-z_]+\]", " ", query).strip() or query  # placeholders carry no meaning
        filters = dict(filters) if filters else None
        # a caller-supplied access_level filter may only NARROW the role's clearance
        if filters and "access_level" in filters:
            req = filters.pop("access_level")
            req = req.get("$in", [req]) if isinstance(req, dict) else [req]
            namespaces = [n for n in namespaces if n in req]
        scope_filter = scope.metadata_filter()  # departments / document types the account may read
        if scope_filter:
            filters = {"$and": [filters, scope_filter]} if filters else scope_filter
        sparse = self.bm25.encode_query(query)
        # candidate pool: the offline lexical reranker needs a wide pool; Pinecone's cross-encoder is precise, so a
        # small pool is enough and every result costs a round trip of up to 3.5 KB from the vector database
        remote = self.remote is not None and not chaos.is_active("vector_db")
        candidates = (max(top_k * 2, s.pinecone_candidates) if remote else max(top_k * 3, 30)) if rerank else top_k
        timings: dict[str, int] = {}
        t0 = time.perf_counter()
        emit("retrieval", "Hybrid search started", query=query, namespaces=namespaces, filters=filters or {},
             scope=scope.as_dict(),
             alpha=s.hybrid_alpha)

        backend, degraded, notes = "local", False, []
        hits: list[Hit] = []
        if self.remote is not None or chaos.is_active("vector_db"):
            try:
                if self.remote is None:  # lets the outage drill run without a Pinecone key
                    raise VectorStoreError("simulated Pinecone outage (chaos mode)")
                dense = await self.embedder.embed_query(query)
                timings["embed_ms"] = int((time.perf_counter() - t0) * 1000)
                t1 = time.perf_counter()
                results = await asyncio.gather(*[
                    self.remote.query(dense, sparse, namespace=ns, top_k=candidates, flt=filters,
                                      alpha=s.hybrid_alpha) for ns in namespaces])
                timings["search_ms"] = int((time.perf_counter() - t1) * 1000)
                hits = [h for r in results for h in r]
                backend = "pinecone"
            except VectorStoreError as exc:
                degraded = True
                notes.append("Vector database unavailable - answered from the local fallback index.")
                emit("error", "Pinecone failed; falling back to local hybrid index", error=str(exc))
                log.warning("retrieval.degraded", error=str(exc))
        if backend == "local":
            dense = await self.local_embedder.embed_query(query)
            results = await asyncio.gather(*[
                self.local.query(dense, sparse, namespace=ns, top_k=candidates, flt=filters,
                                 alpha=s.hybrid_alpha) for ns in namespaces])
            hits = [h for r in results for h in r]

        hits.sort(key=lambda h: h.score, reverse=True)
        reranker = "disabled"
        if rerank:
            t2 = time.perf_counter()
            hits, reranker = await self.reranker.rerank(query, hits[:candidates], top_k)
            timings["rerank_ms"] = int((time.perf_counter() - t2) * 1000)
        hits = hits[:top_k]
        timings["total_ms"] = int((time.perf_counter() - t0) * 1000)
        floor = s.min_relevance_pinecone if backend == "pinecone" else s.min_relevance_local
        best = max((h.rerank_score or 0.0 for h in hits), default=0.0)
        if rerank and floor > 0 and hits and best < floor:  # nothing relevant: say so instead of guessing
            emit("retrieval", f"No sufficiently relevant documents (best {best:.2f} < {floor:.2f})", best=best)
            hits = []
        elif rerank and floor > 0 and reranker.startswith("pinecone/"):
            # the cross-encoder's scores are calibrated (relevant ~0.9, unrelated ~0.001): drop every unrelated
            # section instead of padding the answer with it. The lexical fallback is not calibrated, so it keeps all.
            kept = [h for h in hits if (h.rerank_score or 0.0) >= floor]
            if len(kept) < len(hits):
                emit("retrieval", f"Dropped {len(hits) - len(kept)} unrelated sections (relevance < {floor:.2f})")
            hits = kept
        elif rerank and hits and reranker == "lexical":
            # the lexical scores are not calibrated, but they are comparable within one question: keep sections
            # close to the best match instead of padding the answer with weakly related ones
            cut = best * s.lexical_relative_floor
            kept = [h for h in hits if (h.rerank_score or 0.0) >= cut]
            if len(kept) < len(hits):
                emit("retrieval", f"Dropped {len(hits) - len(kept)} weakly related sections")
            hits = kept

        hits = [h for h in hits if scope.allows(h.metadata)]  # defence in depth after the store's own filter
        for h in hits:  # retrieved-content validation
            h.text, flags = sanitize_retrieved(h.text)
            if flags:
                h.flags = flags
                emit("security", f"Neutralised instruction-like content in {h.id}", chunk=h.id, flags=flags)

        emit("retrieval", f"Retrieved {len(hits)} chunks via {backend} (+{reranker} rerank) in "
             f"{timings['total_ms']} ms", timings=timings,
             backend=backend, degraded=degraded, results=[
                 {"id": h.id, "score": round(h.score, 3), "dense": _r(h.dense_score), "sparse": _r(h.sparse_score),
                  "rerank": h.rerank_score, "access": h.metadata.get("access_level")} for h in hits])
        return RetrievalResult(hits=hits, backend=backend, reranker=reranker, namespaces=namespaces,
                               degraded=degraded, notes=notes)


def _r(x):
    return None if x is None else round(x, 3)


@lru_cache
def get_retriever() -> HybridRetriever:
    return HybridRetriever()
