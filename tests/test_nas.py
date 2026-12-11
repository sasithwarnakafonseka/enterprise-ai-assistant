"""NAS ingestion: folder-convention classification, parsers, incremental sync, path safety."""
import io
import os

import docx
import pytest
from pypdf import PdfWriter

from app.ingestion.nas_sync import classify, doc_id_for, sync
from app.ingestion.sources import LocalFolderSource
from app.retrieval.documents import load_chunks


def _docx_bytes() -> bytes:
    d = docx.Document()
    d.add_heading("Card Switch Design", level=1)
    d.add_paragraph("The card switch authorises card transactions.")
    d.add_heading("Capacity", level=1)
    d.add_paragraph("Connection pool of 50 shared with reconciliation.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


@pytest.fixture()
def nas(tmp_path):
    root = tmp_path / "share"
    for rel, data in {
        "confidential/payments/architecture/card-switch-design.docx": _docx_bytes(),
        "internal/operations/runbooks/failover-runbook.md": b"# Failover\n\n## Steps\n\n1. Promote replica.\n",
        "internal/hr/leave-policy.txt": b"Annual leave is 21 days.\n\nCarry over up to 5 days.",
        "unsorted-board-paper.txt": b"Board discussed capital adequacy.",
        "public/~$lockfile.docx": b"x",
        "internal/.hidden.md": b"secret",
        "internal/tool.exe": b"MZ",
    }.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return root


def test_classification_fails_closed():
    assert classify("confidential/payments/x.pdf") == {"access_level": "confidential", "department": "payments",
                                                       "document_type": "document"}
    assert classify("internal/ops/incident-rca.pdf")["document_type"] == "incident"
    assert classify("random/folder/file.pdf")["access_level"] == "restricted"   # unknown folder -> restricted
    assert classify("file-at-root.pdf")["access_level"] == "restricted"


def test_sync_parses_classifies_and_is_incremental(nas, tmp_path):
    cache = tmp_path / "cache"
    r1 = sync(LocalFolderSource(nas, "nas"), cache)
    assert r1.scanned == 4 and len(r1.added) == 4 and not r1.failed            # lock/hidden/exe skipped
    assert r1.by_access_level == {"confidential": 1, "internal": 2, "restricted": 1}
    chunks = load_chunks(cache)
    design = [c for c in chunks if c.metadata["doc_id"] == doc_id_for(
        "confidential/payments/architecture/card-switch-design.docx")]
    assert {c.metadata["section"] for c in design} >= {"Card Switch Design", "Capacity"}
    assert all(c.metadata["access_level"] == "confidential" for c in design)

    r2 = sync(LocalFolderSource(nas, "nas"), cache)                            # nothing changed
    assert r2.unchanged == 4 and not r2.changed

    (nas / "internal/hr/leave-policy.txt").write_bytes(b"Annual leave is 24 days.")
    os.utime(nas / "internal/hr/leave-policy.txt", (1, 2_000_000_000))
    (nas / "unsorted-board-paper.txt").unlink()
    r3 = sync(LocalFolderSource(nas, "nas"), cache)
    assert r3.updated == ["internal/hr/leave-policy.txt"] and r3.removed == ["unsorted-board-paper.txt"]
    assert not (cache / f"{doc_id_for('unsorted-board-paper.txt')}.md").exists()


def test_corrupt_file_does_not_stop_sync(nas, tmp_path):
    (nas / "internal/ops-broken.pdf").write_bytes(b"%PDF-1.4 not really a pdf")
    r = sync(LocalFolderSource(nas, "nas"), tmp_path / "c")
    assert "internal/ops-broken.pdf" in r.failed and len(r.added) == 4


def test_scanned_pdf_reported_not_indexed(nas, tmp_path):
    w = PdfWriter()
    w.add_blank_page(200, 200)
    buf = io.BytesIO()
    w.write(buf)
    (nas / "internal/scanned.pdf").write_bytes(buf.getvalue())
    r = sync(LocalFolderSource(nas, "nas"), tmp_path / "c")
    assert "OCR" in r.failed["internal/scanned.pdf"]


def test_path_escape_blocked(nas, tmp_path):
    src = LocalFolderSource(nas)
    (tmp_path / "outside.md").write_text("x")
    for bad in ("../outside.md", "/etc/passwd"):
        with pytest.raises(PermissionError):
            src.read_bytes(bad)
    os.symlink(tmp_path / "outside.md", nas / "internal/link.md")
    assert "internal/link.md" not in [f.rel_path for f in src.list_files()]
    with pytest.raises(PermissionError):
        src.read_bytes("internal/link.md")
