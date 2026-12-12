"""Load markdown documents and split them into section-level chunks.

Section chunking (one chunk per `##` heading) is deliberate: it lets the
RLM research agent pull *targeted sections* (e.g. only "Root Cause") instead of
whole documents, which is the core idea of recursive context management.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Chunk:
    id: str
    text: str
    metadata: dict = field(default_factory=dict)

    @property
    def doc_id(self) -> str:
        return self.metadata["doc_id"]


def _parse_front_matter(raw: str) -> tuple[dict, str]:
    if not raw.startswith("---"):
        return {}, raw
    _, fm, body = raw.split("---", 2)
    meta: dict = {}
    for line in fm.strip().splitlines():
        key, _, value = line.partition(":")
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[key.strip()] = [v.strip() for v in value[1:-1].split(",") if v.strip()]
        else:
            meta[key.strip()] = value
    return meta, body


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def load_documents(directory: Path) -> list[dict]:
    docs = []
    for path in sorted(directory.glob("*.md")):
        meta, body = _parse_front_matter(path.read_text(encoding="utf-8"))
        meta["source_file"] = path.name
        docs.append({"metadata": meta, "body": body})
    return docs


def chunk_document(doc: dict) -> list[Chunk]:
    meta, body = doc["metadata"], doc["body"]
    # split on level-2 headings, keep heading with its content
    parts = re.split(r"\n(?=## )", body.strip())
    chunks: list[Chunk] = []
    created = meta.get("created_date", "1970-01-01")
    base = {
        "doc_id": meta["doc_id"],
        "title": meta.get("title", ""),
        "document_type": meta.get("document_type", "unknown"),
        "department": meta.get("department", "general"),
        "access_level": meta.get("access_level", "restricted"),  # unclassified -> admins only (fail closed)
        "created_date": created,
        "created_ts": int(created.replace("-", "")),  # numeric for $gte/$lte filters
        "tags": meta.get("tags", []),
        "source_file": meta.get("source_file", ""),
    }
    for key in ("severity", "system", "root_cause_category"):
        if key in meta:
            base[key] = meta[key]
    for i, part in enumerate(parts):
        lines = part.strip().splitlines()
        heading = lines[0].lstrip("#").strip() if lines else f"part-{i}"
        section = "Overview" if lines and lines[0].startswith("# ") else heading
        text = part.strip()
        if len(text) < 20:
            continue
        chunk_id = f"{meta['doc_id']}#{_slug(section) or i}"
        chunks.append(Chunk(id=chunk_id, text=f"{base['title']} — {section}\n{text}",
                            metadata={**base, "section": section, "chunk_id": chunk_id}))
    return chunks


def load_chunks(directory: Path) -> list[Chunk]:
    out: list[Chunk] = []
    for doc in load_documents(directory):
        out.extend(chunk_document(doc))
    return out


def load_corpus() -> list[Chunk]:
    """All indexed sources: the bundled documents plus anything synced from the NAS."""
    from app.core.config import get_settings

    out: list[Chunk] = []
    for d in get_settings().corpus_dirs():
        out.extend(load_chunks(d))
    return out


def catalog(chunks: list[Chunk]) -> list[dict]:
    """Document-level catalog (metadata + section names, no content).

    This is what the RLM planner is allowed to *explore* before deciding what to
    read, instead of loading full documents into the context window.
    """
    docs: dict[str, dict] = {}
    for c in chunks:
        m = c.metadata
        d = docs.setdefault(m["doc_id"], {
            k: m.get(k) for k in ("doc_id", "title", "document_type", "department", "access_level",
                                  "created_date", "tags", "severity", "system", "root_cause_category")
        })
        d.setdefault("sections", []).append(m["section"])
    return list(docs.values())
