"""Second-stage reranking.

Hybrid retrieval optimises recall; the reranker re-orders the candidate set for
precision. Pinecone's hosted cross-encoder (bge-reranker-v2-m3) is used when
available, otherwise a cheap lexical reranker (query-term coverage + section
title match) keeps behaviour deterministic offline.
"""
from __future__ import annotations

import asyncio

from app.core.config import get_settings
from app.core.logging import get_logger
from app.retrieval.sparse import tokenize
from app.retrieval.stores import Hit

log = get_logger(__name__)


def lexical_rerank(query: str, hits: list[Hit]) -> list[Hit]:
    q = set(tokenize(query))
    for h in hits:
        body = set(tokenize(h.text))
        title = set(tokenize(h.metadata.get("section", "") + " " + h.metadata.get("title", "")))
        coverage = len(q & body) / max(len(q), 1)
        title_bonus = 0.15 * len(q & title) / max(len(q), 1)
        h.rerank_score = round(0.6 * h.score + 0.4 * coverage + title_bonus, 4)
    return sorted(hits, key=lambda h: h.rerank_score or 0, reverse=True)


class Reranker:
    def __init__(self):
        s = get_settings()
        self.pc = None
        if s.rerank_enabled and s.pinecone_api_key and s.vector_backend == "pinecone":
            from pinecone import Pinecone

            self.pc = Pinecone(api_key=s.pinecone_api_key)

    async def rerank(self, query: str, hits: list[Hit], top_n: int) -> tuple[list[Hit], str]:
        if not hits:
            return hits, "none"
        if self.pc is not None:
            try:
                res = await asyncio.wait_for(asyncio.to_thread(
                    self.pc.inference.rerank, model="bge-reranker-v2-m3", query=query,
                    documents=[{"id": h.id, "text": h.text[:2000]} for h in hits],
                    top_n=min(top_n, len(hits)), return_documents=False), timeout=8)
                ordered = []
                for row in res.data:
                    h = hits[row["index"]]
                    h.rerank_score = round(float(row["score"]), 4)
                    ordered.append(h)
                return ordered, "pinecone/bge-reranker-v2-m3"
            except Exception as exc:
                log.warning("rerank.fallback", error=str(exc))
        return lexical_rerank(query, hits)[:top_n], "lexical"
