"""Turn source files (md, txt, pdf, docx) into section-structured markdown.

The output uses `## ` headings so the existing section chunker (and therefore
RLM targeted-section reads and chunk-level citations) works for every format.
"""
from __future__ import annotations

import io
import re

SECTION_TARGET_CHARS = 1500


def _sectionize_plain(text: str) -> str:
    """No headings available: group paragraphs into ~1500-char parts."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    parts, cur = [], ""
    for p in paras:
        if cur and len(cur) + len(p) > SECTION_TARGET_CHARS:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        parts.append(cur)
    return "\n\n".join(f"## Part {i + 1}\n\n{p}" for i, p in enumerate(parts))


def parse_markdown(data: bytes) -> tuple[dict, str]:
    from app.retrieval.documents import _parse_front_matter

    meta, body = _parse_front_matter(data.decode("utf-8", "replace"))
    if "\n## " not in "\n" + body:
        body = _sectionize_plain(body)
    return meta, body


def parse_text(data: bytes) -> tuple[dict, str]:
    return {}, _sectionize_plain(data.decode("utf-8", "replace"))


def parse_pdf(data: bytes) -> tuple[dict, str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise ValueError("encrypted PDF skipped")
    pages = [(page.extract_text() or "").strip() for page in reader.pages[:300]]
    title = (reader.metadata.title if reader.metadata and reader.metadata.title else "") or ""
    body = "\n\n".join(f"## Page {i + 1}\n\n{t}" for i, t in enumerate(pages) if t)
    if not body:
        raise ValueError("no extractable text (scanned PDF needs OCR)")
    return ({"title": title} if title else {}), body


def parse_docx(data: bytes) -> tuple[dict, str]:
    import docx

    d = docx.Document(io.BytesIO(data))
    lines, has_headings = [], False
    for p in d.paragraphs:
        text = p.text.strip()
        if not text:
            continue
        style = (p.style.name or "").lower() if p.style is not None else ""
        if style.startswith("heading") or style == "title":
            has_headings = True
            lines.append(f"\n## {text}\n")
        else:
            lines.append(text)
    for t in d.tables:  # tables as pipe rows
        rows = ["| " + " | ".join(c.text.strip() for c in r.cells) + " |" for r in t.rows]
        if rows:
            lines.append("\n" + "\n".join(rows))
    body = "\n\n".join(lines)
    title = d.core_properties.title or ""
    return ({"title": title} if title else {}), (body if has_headings else _sectionize_plain(body))


PARSERS = {".md": parse_markdown, ".txt": parse_text, ".pdf": parse_pdf, ".docx": parse_docx}


def parse(rel_path: str, data: bytes) -> tuple[dict, str]:
    ext = "." + rel_path.rsplit(".", 1)[-1].lower()
    return PARSERS[ext](data)
