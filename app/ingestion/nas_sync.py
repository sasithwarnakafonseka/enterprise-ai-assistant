"""Incremental sync from a NAS into the knowledge base.

    NAS share ──(read-only)──► parse ──► classify ──► data/nas_documents/*.md ──► ingest (Pinecone + local)

Folder convention on the share decides access, so the NAS's own structure is the
security policy and nothing is opened up by accident:

    <access_level>/<department>/<optional subfolders>/<file>
    e.g.  confidential/payments/architecture/card-switch-design.pdf

* access level = first folder: public | internal | confidential | restricted.
  ANY OTHER first folder (or a file at the root) is classified **restricted**
  (fail-closed: an unclassified document is visible to administrators only)
* department   = second folder (default "general")
* document type= from folder/file keywords (incident, policy, runbook, ...)
* doc id       = "NAS-" + hash of the path (stable across syncs)

Incremental: a manifest keeps sha256 per file; only new or changed files are
parsed, and files deleted on the NAS are removed from the knowledge base.
Text from the NAS is untrusted: prompt-injection lines are neutralised at
retrieval time like every other document.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app.core.logging import get_logger
from app.ingestion.parsers import parse
from app.ingestion.sources import DocumentSource
from app.security.rbac import ACCESS_LEVELS

log = get_logger(__name__)

TYPE_KEYWORDS = [
    ("incident", ("incident", "postmortem", "post-mortem", "outage", "rca")),
    ("runbook", ("runbook", "playbook", "sop", "procedure")),
    ("policy", ("policy", "policies", "standard", "guideline")),
    ("architecture", ("architecture", "design", "hld", "lld")),
    ("product_spec", ("spec", "specification", "prd", "requirements")),
    ("meeting_notes", ("meeting", "minutes", "mom", "notes")),
]


def classify(rel_path: str) -> dict:
    parts = rel_path.lower().split("/")
    access = parts[0] if len(parts) > 1 and parts[0] in ACCESS_LEVELS else "restricted"
    department = parts[1] if len(parts) > 2 and parts[0] in ACCESS_LEVELS else "general"
    department = re.sub(r"[^a-z0-9_]+", "_", department).strip("_") or "general"
    doc_type = next((t for t, kws in TYPE_KEYWORDS if any(k in rel_path.lower() for k in kws)), "document")
    return {"access_level": access, "department": department, "document_type": doc_type}


def doc_id_for(rel_path: str) -> str:
    return "NAS-" + hashlib.sha256(rel_path.encode()).hexdigest()[:10].upper()


def _yaml_safe(v: str) -> str:
    return re.sub(r"[\r\n\[\]]+", " ", str(v)).strip()[:200]


@dataclass
class SyncReport:
    source: str
    scanned: int = 0
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: int = 0
    failed: dict[str, str] = field(default_factory=dict)
    by_access_level: dict[str, int] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.removed)

    def as_dict(self) -> dict:
        return {"source": self.source, "scanned": self.scanned, "added": len(self.added),
                "updated": len(self.updated), "removed": len(self.removed), "unchanged": self.unchanged,
                "failed": self.failed, "by_access_level": self.by_access_level}


def sync(source: DocumentSource, cache_dir: Path) -> SyncReport:
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = cache_dir / "_manifest.json"
    manifest: dict = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    report = SyncReport(source=source.name)
    seen: set[str] = set()

    for f in source.list_files():
        report.scanned += 1
        seen.add(f.rel_path)
        prev = manifest.get(f.rel_path)
        if prev and prev["mtime"] == f.mtime and prev["size"] == f.size:
            report.unchanged += 1
            report.by_access_level[prev["access_level"]] = report.by_access_level.get(prev["access_level"], 0) + 1
            continue
        try:
            data = source.read_bytes(f.rel_path)
            digest = hashlib.sha256(data).hexdigest()
            if prev and prev["sha256"] == digest:
                manifest[f.rel_path].update(mtime=f.mtime, size=f.size)
                report.unchanged += 1
                continue
            meta, body = parse(f.rel_path, data)
            cls = classify(f.rel_path)
            # a file may name itself (doc id, title, tags...) but NEVER its own access level or department:
            # those come only from the folder it sits in
            own_id = str(meta.get("doc_id", ""))
            doc_id = own_id if re.fullmatch(r"[A-Z]{2,6}-[A-Z0-9-]{1,24}", own_id) else doc_id_for(f.rel_path)
            if doc_id in {v["doc_id"] for k, v in manifest.items() if k != f.rel_path}:
                doc_id = doc_id_for(f.rel_path)  # two files claiming one id: the second gets its path-based id
            created = datetime.fromtimestamp(f.mtime, tz=timezone.utc).date().isoformat()
            title = meta.get("title") or Path(f.rel_path).stem.replace("_", " ").replace("-", " ").title()
            front = {
                "doc_id": doc_id, "title": _yaml_safe(title), "document_type": cls["document_type"],
                "department": cls["department"], "access_level": cls["access_level"], "created_date": created,
                "source": f"{source.name}:{_yaml_safe(f.rel_path)}", "tags": f"[nas, {cls['department']}]",
            }
            for k in ("severity", "system", "root_cause_category"):
                if meta.get(k):
                    front[k] = _yaml_safe(meta[k])
            if isinstance(meta.get("tags"), list):
                front["tags"] = "[" + ", ".join(_yaml_safe(t) for t in meta["tags"][:12]) + "]"
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(meta.get("created_date", ""))):
                front["created_date"] = meta["created_date"]
            if meta.get("document_type") and cls["document_type"] == "document":
                front["document_type"] = _yaml_safe(meta["document_type"])
            md = "---\n" + "\n".join(f"{k}: {v}" for k, v in front.items()) + f"\n---\n# {front['title']}\n\n{body}\n"
            (cache_dir / f"{doc_id}.md").write_text(md, encoding="utf-8")
            (report.updated if prev else report.added).append(f.rel_path)
            manifest[f.rel_path] = {"doc_id": doc_id, "sha256": digest, "mtime": f.mtime, "size": f.size,
                                    "access_level": cls["access_level"]}
            report.by_access_level[cls["access_level"]] = report.by_access_level.get(cls["access_level"], 0) + 1
        except Exception as exc:  # one bad file never stops the sync
            report.failed[f.rel_path] = f"{type(exc).__name__}: {exc}"[:200]
            log.warning("nas.file_failed", path=f.rel_path, error=str(exc)[:200])

    for rel in [r for r in manifest if r not in seen]:  # deleted on the NAS -> remove from the knowledge base
        (cache_dir / f"{manifest[rel]['doc_id']}.md").unlink(missing_ok=True)
        report.removed.append(rel)
        del manifest[rel]

    manifest_path.write_text(json.dumps(manifest, indent=1))
    log.info("nas.sync", **report.as_dict())
    return report
