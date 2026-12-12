"""Dense embedding providers behind one async interface.

* pinecone - Pinecone Inference `multilingual-e5-large` (1024-d). Default: only
  one external key (Pinecone) is needed for the whole retrieval stack.
* openai   - text-embedding-3-small (1536-d).
* local    - deterministic feature-hashing embedding (512-d). No network; used
  for offline tests and as the degraded-mode encoder.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import zlib
from typing import Protocol

from app.core.config import get_settings
from app.retrieval.sparse import tokenize


class Embedder(Protocol):
    dimension: int
    name: str

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...


class HashingEmbedder:
    name = "local-hashing-512"
    dimension = 512

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dimension
        toks = tokenize(text)
        feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
        for f in feats:
            h = zlib.crc32(f.encode())
            sign = 1.0 if hashlib.md5(f.encode(), usedforsecurity=False).digest()[0] & 1 else -1.0
            v[h % self.dimension] += sign
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class PineconeEmbedder:
    name = "pinecone/multilingual-e5-large"
    dimension = 1024
    model = "multilingual-e5-large"

    def __init__(self, api_key: str):
        from pinecone import Pinecone

        self.pc = Pinecone(api_key=api_key)
        self._cache: dict[str, list[float]] = {}

    def _embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 90):  # API batch limit is 96
            res = self.pc.inference.embed(model=self.model, inputs=texts[i:i + 90],
                                          parameters={"input_type": input_type, "truncate": "END"})
            out.extend(e["values"] for e in res.data)
        return out

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self._embed, texts, "passage")

    async def embed_query(self, text: str) -> list[float]:
        key = text.strip().lower()
        if (hit := self._cache.get(key)) is not None:  # repeated questions skip a round trip
            return hit
        vec = (await asyncio.to_thread(self._embed, [text], "query"))[0]
        if len(self._cache) >= 512:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = vec
        return vec


class OpenAIEmbedder:
    name = "openai/text-embedding-3-small"
    dimension = 1536

    def __init__(self, api_key: str):
        from langchain_openai import OpenAIEmbeddings

        self.client = OpenAIEmbeddings(model="text-embedding-3-small", api_key=api_key)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self.client.aembed_documents(texts)

    async def embed_query(self, text: str) -> list[float]:
        return await self.client.aembed_query(text)


class OnPremEmbedder(OpenAIEmbedder):
    """Self-hosted embeddings via an OpenAI-compatible endpoint (Ollama, vLLM, TEI)."""

    def __init__(self, base_url: str, model: str, dimension: int, api_key: str = ""):
        from langchain_openai import OpenAIEmbeddings

        self.name, self.dimension = f"onprem/{model}", dimension
        self.client = OpenAIEmbeddings(model=model, base_url=base_url, api_key=api_key or "not-needed",
                                       check_embedding_ctx_length=False)


def get_embedder() -> Embedder:
    """Provider registry: switch with EMBEDDING_PROVIDER, no code changes."""
    s = get_settings()
    if s.embedding_provider == "pinecone" and s.pinecone_api_key:
        return PineconeEmbedder(s.pinecone_api_key)
    if s.embedding_provider == "openai" and s.openai_api_key:
        return OpenAIEmbedder(s.openai_api_key)
    if s.embedding_provider == "onprem" and s.onprem_base_url:
        return OnPremEmbedder(s.onprem_base_url, s.onprem_embedding_model, s.onprem_embedding_dim, s.onprem_api_key)
    return HashingEmbedder()
