"""Ingest data/documents into the local hybrid index and (if configured) Pinecone.

    python scripts/ingest.py            # local + pinecone (if PINECONE_API_KEY set)
    python scripts/ingest.py --local    # local index only
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.core.events import emit  # noqa: E402
from app.retrieval.documents import load_corpus  # noqa: E402
from app.retrieval.embeddings import HashingEmbedder, get_embedder  # noqa: E402
from app.retrieval.sparse import BM25Encoder  # noqa: E402
from app.retrieval.stores import LocalHybridStore, PineconeHybridStore  # noqa: E402


def _fingerprint(c) -> str:
    """Content + metadata of one section: if neither changed, its vectors in Pinecone are still right."""
    meta = {k: v for k, v in sorted(c.metadata.items()) if v is not None}
    return hashlib.sha256((c.text + json.dumps(meta, sort_keys=True, default=str)).encode()).hexdigest()[:20]


async def ingest(local_only: bool = False, full: bool = False) -> dict:
    """Rebuild the local index (always) and bring Pinecone up to date.

    Incremental by default: only sections that are new or changed are embedded and uploaded, and sections that
    disappeared (or moved to another access level) are deleted - re-indexing unchanged documents takes seconds
    instead of minutes. `full=True` re-uploads everything (also refreshes keyword weights of unchanged sections).
    """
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
        created = store.ensure_index()
        manifest_path = s.index_dir / f"pinecone_{s.pinecone_index}.json"
        old = {} if (created or full or not manifest_path.exists()) else json.loads(manifest_path.read_text())
        new = {c.id: [_fingerprint(c), c.metadata["access_level"]] for c in chunks}
        changed = [i for i, c in enumerate(chunks) if old.get(c.id) != new[c.id]]
        gone: dict[str, list[str]] = {}
        for cid, (_, ns) in old.items():
            if cid not in new or new[cid][1] != ns:  # removed, or moved to another access level
                gone.setdefault(ns, []).append(cid)
        emit("tool", f"Pinecone: {len(changed)} new or changed sections to upload, "
                     f"{sum(map(len, gone.values()))} to remove, {len(chunks) - len(changed)} unchanged")
        if changed:
            emit("tool", f"Pinecone: creating vectors for {len(changed)} sections…")
            dense = await embedder.embed_documents([chunks[i].text for i in changed])
            batches = store.batches([chunks[i] for i in changed], dense, [sparse[i] for i in changed])
            done = 0
            for g in range(0, len(batches), 4):  # 4 uploads at a time; report after each group
                group = batches[g:g + 4]
                done += sum(await asyncio.gather(*[asyncio.to_thread(store.upsert_batch, ns, v) for ns, v in group]))
                emit("tool", f"Pinecone: uploaded {done} of {len(changed)} sections")
        removed = await asyncio.to_thread(store.delete_ids, gone) if gone else 0
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(new))
        summary.update(pinecone=True, embedder=embedder.name, index=s.pinecone_index, uploaded=len(changed),
                       removed=removed, unchanged=len(chunks) - len(changed))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--full", action="store_true", help="re-upload every section to Pinecone")
    a = ap.parse_args()
    print(json.dumps(asyncio.run(ingest(a.local, a.full))))
