"""Hybrid retrieval: pgvector cosine + Postgres full-text, with tag filter."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Float, Select, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.knowledge_chunk import KnowledgeChunk
from app.db.models.knowledge_document import DocumentStatus, DocumentTag, KnowledgeDocument
from app.rag.ingest import embed_query

# Keep answers grounded: ignore weak matches.
MIN_SCORE = 0.2


async def search(
    session: AsyncSession,
    *,
    query: str,
    tag: DocumentTag | str | None = None,
    k: int = 3,
) -> list[dict[str, Any]]:
    query = query.strip()
    if not query or k <= 0:
        return []

    qvec = await embed_query(query)
    ts_query = func.websearch_to_tsquery("english", query)
    vector_score = (1 - KnowledgeChunk.embedding.cosine_distance(qvec)).label("vector_score")
    text_score = func.ts_rank_cd(
        func.to_tsvector("english", KnowledgeChunk.content), ts_query
    ).label("text_score")
    # Full-text is sparse here; weight semantic similarity higher.
    score = cast((0.8 * vector_score + 0.2 * func.coalesce(text_score, 0.0)), Float).label("score")

    stmt: Select[tuple[KnowledgeChunk, KnowledgeDocument, float]] = (
        select(KnowledgeChunk, KnowledgeDocument, score)
        .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
        .where(KnowledgeDocument.status == DocumentStatus.READY)
    )
    if tag:
        stmt = stmt.where(KnowledgeDocument.tag == DocumentTag(tag))

    rows = (await session.execute(stmt.order_by(score.desc()).limit(k))).all()
    results: list[dict[str, Any]] = []
    for row in rows:
        chunk, doc, value = row.tuple()  # type: ignore[misc]
        score_value = float(value or 0.0)
        if score_value < MIN_SCORE:
            continue
        results.append(
            {
                "score": round(score_value, 4),
                "content": chunk.content,
                "chunk_index": chunk.chunk_index,
                "document": {
                    "id": doc.id,
                    "filename": doc.filename,
                    "tag": doc.tag.value,
                },
                "citation": f"From {doc.filename} ({doc.tag.value}, chunk {chunk.chunk_index + 1})",
            }
        )
    return results
