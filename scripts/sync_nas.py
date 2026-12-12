"""Sync internal documents from the NAS, then re-index what changed.

    NAS_PATH=/Volumes/knowledge python scripts/sync_nas.py           # mounted share
    NAS_SMB_SERVER=nas01 NAS_SMB_SHARE=knowledge ... python scripts/sync_nas.py   # direct SMB 3
    python scripts/sync_nas.py --path ./some/folder                  # any folder (testing)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.ingestion.nas_sync import sync  # noqa: E402
from app.ingestion.sources import LocalFolderSource, build_source  # noqa: E402


async def run(path: str | None = None, reindex: bool = True) -> dict:
    s = get_settings()
    source = LocalFolderSource(path, name="folder") if path else build_source()
    cache = s.nas_cache_dir
    if source is None:  # DOCUMENT_SOURCE=local: parse files dropped into DOCUMENTS_DIR/<level>/...
        from app.ingestion.sources import LevelFoldersSource

        source, cache = LevelFoldersSource(s.documents_dir), s.local_cache_dir
    report = sync(source, cache)
    result = report.as_dict()
    if report.changed and reindex:
        from scripts.ingest import ingest

        result["index"] = await ingest(local_only=False)
        if report.removed and result["index"].get("pinecone"):
            from app.ingestion.nas_sync import doc_id_for
            from app.retrieval.embeddings import get_embedder
            from app.retrieval.stores import PineconeHybridStore

            store = PineconeHybridStore(s.pinecone_api_key, s.pinecone_index, get_embedder().dimension)
            result["pinecone_removed_vectors"] = store.delete_documents(
                [doc_id_for(r) for r in report.removed])
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", help="sync from this folder instead of the configured NAS")
    ap.add_argument("--no-reindex", action="store_true")
    ap.add_argument("--summary", action="store_true", help="one-line output")
    a = ap.parse_args()
    r = asyncio.run(run(a.path, not a.no_reindex))
    if a.summary:
        failed = f", {len(r['failed'])} failed" if r["failed"] else ""
        print(f"  document sync ({r['source']}): {r['scanned']} files, +{r['added']} new, "
              f"~{r['updated']} changed, -{r['removed']} removed{failed}")
    else:
        print(json.dumps(r, indent=1))
