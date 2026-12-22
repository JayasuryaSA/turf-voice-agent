from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.escalation_request import EscalationStatus


class EscalationCreate(BaseModel):
    caller_phone: str | None = Field(default=None, max_length=20, examples=["+919999999999"])
    reason: str = Field(min_length=1, max_length=1000, examples=["Caller asked for a human"])
    summary: str = Field(
        min_length=1,
        max_length=2000,
        examples=["Caller wants help changing a booking"],
    )
    transcript_snippet: list[dict[str, str]] = Field(default_factory=list)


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
