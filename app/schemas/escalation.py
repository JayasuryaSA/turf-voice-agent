from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.escalation_request import EscalationStatus


class EscalationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    caller_phone: str | None
    reason: str
    summary: str
    transcript_snippet: list[dict[str, str]]
    status: EscalationStatus
    telegram_message_id: int | None
    created_at: datetime


class EscalationUpdate(BaseModel):
    status: Literal[EscalationStatus.ACKNOWLEDGED, EscalationStatus.RESOLVED] = Field(
        examples=["resolved"]
    )
