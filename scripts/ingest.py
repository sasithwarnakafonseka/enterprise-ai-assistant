"""Ingest data/documents into the local hybrid index and (if configured) Pinecone.

    python scripts/ingest.py            # local + pinecone (if PINECONE_API_KEY set)
    python scripts/ingest.py --local    # local index only
"""
from __future__ import annotations

import argparse
import json
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.retrieval.documents import load_corpus  # noqa: E402
from app.retrieval.embeddings import HashingEmbedder, get_embedder  # noqa: E402
from app.retrieval.sparse import BM25Encoder  # noqa: E402
from app.retrieval.stores import LocalHybridStore, PineconeHybridStore  # noqa: E402


async def ingest(local_only: bool = False) -> dict:
    s = get_settings()
    chunks = load_corpus()
    bm25 = BM25Encoder().fit([c.text for c in chunks])
    bm25.save(s.index_dir / "bm25.json")
    sparse = [bm25.encode_document(c.text) for c in chunks]

    local = LocalHybridStore(s.index_dir / "local_index.json")
    local.build(chunks, await HashingEmbedder().embed_documents([c.text for c in chunks]), sparse)
    summary = {"chunks": len(chunks), "documents": len({c.doc_id for c in chunks}), "local": True, "pinecone": False}

    if not local_only and s.vector_backend == "pinecone" and s.pinecone_api_key:
        embedder = get_embedder()
        store = PineconeHybridStore(s.pinecone_api_key, s.pinecone_index, embedder.dimension)
        store.ensure_index()
        dense = await embedder.embed_documents([c.text for c in chunks])
        store.upsert(chunks, dense, sparse)
        summary.update(pinecone=True, embedder=embedder.name, index=s.pinecone_index)
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", action="store_true")
    print(json.dumps(asyncio.run(ingest(ap.parse_args().local))))
