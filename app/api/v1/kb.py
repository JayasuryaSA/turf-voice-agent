"""Public knowledge search endpoint used by the agent tool."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.db.models.knowledge_document import DocumentTag
from app.rag.retriever import search
from app.schemas.knowledge import KnowledgeSearchResult

router = APIRouter(prefix="/kb", tags=["kb"])


@router.get("/search", response_model=list[KnowledgeSearchResult], summary="Search knowledge base")
async def search_kb(
    session: Annotated[AsyncSession, Depends(get_session)],
    q: Annotated[str, Query(min_length=1, max_length=500)],
    tag: DocumentTag | None = None,
    k: Annotated[int, Query(ge=1, le=10)] = 3,
) -> list[dict[str, object]]:
    return await search(session, query=q, tag=tag, k=k)
