from datetime import datetime
from enum import StrEnum

from sqlalchemy import String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.db.models.common import pg_enum


class DocumentTag(StrEnum):
    FAQ = "faq"
    POLICY = "policy"
    LOCATION = "location"
    PRICING = "pricing"
    RULES = "rules"
    OTHER = "other"


class DocumentStatus(StrEnum):
    PENDING = "pending"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_document"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    tag: Mapped[DocumentTag] = mapped_column(pg_enum(DocumentTag, "document_tag"))
    status: Mapped[DocumentStatus] = mapped_column(
        pg_enum(DocumentStatus, "document_status"), server_default=DocumentStatus.PENDING.value
    )
    chunk_count: Mapped[int] = mapped_column(server_default="0")
    storage_path: Mapped[str] = mapped_column(String(500))
    error: Mapped[str | None] = mapped_column(Text)
    uploaded_at: Mapped[datetime] = mapped_column(server_default=func.now())
