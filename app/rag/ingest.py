"""Read, chunk, embed and store a knowledge document."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pypdf import PdfReader
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import SessionLocal
from app.db.models.knowledge_chunk import EMBEDDING_DIMENSIONS, KnowledgeChunk
from app.db.models.knowledge_document import DocumentStatus, KnowledgeDocument
from app.rag.chunking import chunk_text

log = logging.getLogger(__name__)
EMBEDDING_MODEL = "models/gemini-embedding-2"  # text-embedding-004 was shut down 2026-01-14
_embeddings: GoogleGenerativeAIEmbeddings | None = None


def read_document(path: str) -> str:
    file = Path(path)
    suffix = file.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(file))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    return file.read_text(encoding="utf-8", errors="ignore")


def _get_embeddings() -> GoogleGenerativeAIEmbeddings:
    global _embeddings
    if _embeddings is None:
        _embeddings = GoogleGenerativeAIEmbeddings(
            model=EMBEDDING_MODEL,
            google_api_key=settings.google_api_key.get_secret_value(),
            output_dimensionality=EMBEDDING_DIMENSIONS,
        )
    return _embeddings


async def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    return await _get_embeddings().aembed_documents(texts)


async def embed_query(text: str) -> list[float]:
    return await _get_embeddings().aembed_query(text)


async def ingest_document(document_id: int) -> None:
    async with SessionLocal() as session:
        try:
            await _ingest(session, document_id)
        except Exception as exc:
            log.exception("kb.ingest_failed", extra={"document_id": document_id})
            await session.rollback()
            await _mark_failed(document_id, str(exc)[:1000])


async def _ingest(session: AsyncSession, document_id: int) -> None:
    doc = await session.get(KnowledgeDocument, document_id)
    if doc is None:
        return
    doc.status = DocumentStatus.INDEXING
    doc.error = None
    await session.commit()

    text = await asyncio.to_thread(read_document, doc.storage_path)
    chunks = chunk_text(text, doc.tag)
    vectors = await embed_texts(chunks)

    await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id))
    for index, (content, embedding) in enumerate(zip(chunks, vectors, strict=True)):
        session.add(
            KnowledgeChunk(
                document_id=document_id,
                chunk_index=index,
                content=content,
                embedding=embedding,
            )
        )
    doc.chunk_count = len(chunks)
    doc.status = DocumentStatus.READY
    doc.error = None
    await session.commit()


async def _mark_failed(document_id: int, message: str) -> None:
    async with SessionLocal() as session:
        doc = await session.get(KnowledgeDocument, document_id)
        if doc is None:
            return
        doc.status = DocumentStatus.FAILED
        doc.error = message
        doc.chunk_count = 0
        await session.execute(
            delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)
        )
        await session.commit()


async def reindex_document(document_id: int) -> None:
    await ingest_document(document_id)
