"""Tag-aware chunking for knowledge documents."""

from __future__ import annotations

import re

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.db.models.knowledge_document import DocumentTag

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
HEADING = re.compile(r"^(?:#{1,6}\s+|\d+[.)]\s+|[A-Z][A-Z0-9 /-]{3,}:?$)")
_SPLITTER = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    separators=["\n\n", "\n", ". ", " ", ""],
)


def chunk_text(text: str, tag: DocumentTag | str) -> list[str]:
    text = text.replace("\r\n", "\n").strip()
    if not text:
        return []
    tag = DocumentTag(tag) if not isinstance(tag, DocumentTag) else tag
    if tag == DocumentTag.FAQ:
        chunks = _faq_chunks(text)
    elif tag in {DocumentTag.POLICY, DocumentTag.RULES}:
        chunks = _heading_chunks(text)
    else:
        chunks = _size_chunks(text)
    return [c for c in chunks if c.strip()]


def _faq_chunks(text: str) -> list[str]:
    blocks = [b.strip() for b in re.split(r"\n\s*\n+", text) if b.strip()]
    out: list[str] = []
    buf = ""
    for block in blocks:
        candidate = f"{buf}\n\n{block}".strip() if buf else block
        if buf and len(candidate) > CHUNK_SIZE:
            out.append(buf)
            buf = block
        else:
            buf = candidate
    if buf:
        out.append(buf)
    return _resplit_large(out)


def _heading_chunks(text: str) -> list[str]:
    sections: list[str] = []
    current: list[str] = []
    for line in text.split("\n"):
        is_heading = bool(HEADING.match(line.strip()))
        if is_heading and current:
            sections.append("\n".join(current).strip())
            current = [line]
        else:
            current.append(line)
    if current:
        sections.append("\n".join(current).strip())

    out: list[str] = []
    buf = ""
    for section in (s for s in sections if s):
        candidate = f"{buf}\n\n{section}".strip() if buf else section
        if buf and len(candidate) > CHUNK_SIZE:
            out.append(buf)
            buf = section
        elif len(section) < 120 and buf:
            buf = candidate
        else:
            if buf:
                out.append(buf)
            buf = section
    if buf:
        out.append(buf)
    return _resplit_large(out)


def _size_chunks(text: str) -> list[str]:
    return _SPLITTER.split_text(text)


def _resplit_large(chunks: list[str]) -> list[str]:
    out: list[str] = []
    for chunk in chunks:
        out.extend([chunk] if len(chunk) <= CHUNK_SIZE else _SPLITTER.split_text(chunk))
    return out
