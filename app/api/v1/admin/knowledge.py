"""Admin knowledge base: upload, list, reindex, delete."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models.knowledge_chunk import KnowledgeChunk
from app.db.models.knowledge_document import DocumentStatus, DocumentTag, KnowledgeDocument
from app.rag.ingest import ingest_document
from app.schemas.knowledge import KnowledgeDocumentOut

router = APIRouter(
    prefix="/admin/kb",
    tags=["admin-kb"],
    dependencies=[Depends(require_admin)],
)

UPLOAD_DIR = Path("data/uploads")
ALLOWED = {".txt", ".md", ".pdf"}


def _save_upload(file: UploadFile) -> tuple[str, str]:
    name = Path(file.filename or "upload.txt").name
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(status_code=400, detail="Only .txt, .md, .pdf files are supported")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = UPLOAD_DIR / f"{uuid4().hex}-{name}"
    path.write_bytes(file.file.read())
    return name, str(path)


@router.post(
    "",
    response_model=KnowledgeDocumentOut,
    status_code=202,
    summary="Upload a knowledge document",
)
async def upload_document(
    session: Annotated[AsyncSession, Depends(get_session)],
    background: BackgroundTasks,
    file: Annotated[UploadFile, File()],
    tag: Annotated[DocumentTag, Form()] = DocumentTag.OTHER,
) -> KnowledgeDocument:
    filename, storage_path = _save_upload(file)
    doc = KnowledgeDocument(
        filename=filename,
        tag=tag,
        status=DocumentStatus.PENDING,
        storage_path=storage_path,
        chunk_count=0,
    )
    session.add(doc)
    await session.commit()
    await session.refresh(doc)
    background.add_task(ingest_document, doc.id)
    return doc


@router.get("", response_model=list[KnowledgeDocumentOut], summary="List knowledge documents")
async def list_documents(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[KnowledgeDocument]:
    result = await session.execute(select(KnowledgeDocument).order_by(KnowledgeDocument.id.desc()))
    return list(result.scalars().all())


@router.post(
    "/{document_id}/reindex",
    response_model=KnowledgeDocumentOut,
    summary="Reindex a document",
)
async def reindex(
    document_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    background: BackgroundTasks,
) -> KnowledgeDocument:
    doc = await session.get(KnowledgeDocument, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    doc.status = DocumentStatus.PENDING
    doc.error = None
    await session.commit()
    await session.refresh(doc)
    background.add_task(ingest_document, doc.id)
    return doc


@router.delete("/{document_id}", status_code=204, summary="Delete a document")
async def delete_document(
    document_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    doc = await session.get(KnowledgeDocument, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    path = Path(doc.storage_path)
    await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id))
    await session.delete(doc)
    await session.commit()
    if await asyncio.to_thread(path.is_file):
        await asyncio.to_thread(path.unlink, missing_ok=True)
