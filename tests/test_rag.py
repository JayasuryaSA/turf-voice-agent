from __future__ import annotations

from app.db.models.knowledge_document import DocumentTag
from app.rag.chunking import chunk_text


def test_faq_chunking_keeps_qa_blocks() -> None:
    text = "Q: Do you provide bats?\nA: Yes.\n\nQ: Do you have parking?\nA: Yes, free parking."
    chunks = chunk_text(text, DocumentTag.FAQ)
    assert len(chunks) == 1
    assert "Do you provide bats?" in chunks[0]
    assert "free parking" in chunks[0]


def test_policy_chunking_splits_on_headings() -> None:
    text = "# Rules\nWear shoes.\n\n# Refunds\nNo cash refunds.\n\n# Timing\nClose at 10pm."
    chunks = chunk_text(text, DocumentTag.RULES)
    assert any("Rules" in c and "Wear shoes" in c for c in chunks)
    assert any("Refunds" in c and "No cash refunds" in c for c in chunks)


def test_size_chunking_overlaps_long_text() -> None:
    text = ("Paragraph one. " * 80).strip() + "\n\n" + ("Paragraph two. " * 80).strip()
    chunks = chunk_text(text, DocumentTag.OTHER)
    assert len(chunks) >= 2
    assert chunks[0]
    assert chunks[1]


def test_chunk_text_empty() -> None:
    assert chunk_text("   ", DocumentTag.FAQ) == []
