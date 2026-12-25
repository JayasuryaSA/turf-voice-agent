from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.db.models.knowledge_document import DocumentStatus, DocumentTag


class KnowledgeDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    tag: DocumentTag
    status: DocumentStatus
    chunk_count: int
    storage_path: str
    error: str | None
    uploaded_at: datetime


class KnowledgeSearchResult(BaseModel):
    score: float
    content: str
    chunk_index: int
    citation: str
    document: dict[str, object]
