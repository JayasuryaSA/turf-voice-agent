from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.db.models.common import CreatedAt, pg_enum


class EscalationStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class EscalationRequest(CreatedAt, Base):
    __tablename__ = "escalation_request"

    id: Mapped[UUID] = mapped_column(
        primary_key=True, default=uuid4, server_default=func.gen_random_uuid()
    )
    # Nullable: a browser caller may ask for a human before giving a number.
    caller_phone: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    transcript_snippet: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    status: Mapped[EscalationStatus] = mapped_column(
        pg_enum(EscalationStatus, "escalation_status"), server_default=EscalationStatus.OPEN.value
    )
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
