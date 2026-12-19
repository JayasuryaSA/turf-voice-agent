from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.booking import BookingStatus


class HoldRequest(BaseModel):
    facility_sport_id: int = Field(gt=0, examples=[1])
    start_at: datetime = Field(examples=["2030-01-07T07:00:00+05:30"])
    caller_phone: str = Field(min_length=1, max_length=20, examples=["+919999999999"])
    caller_name: str = Field(min_length=1, max_length=120, examples=["Ravi"])


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slot_id: int
    facility_sport_id: int
    slot_start_at: datetime
    slot_end_at: datetime
    caller_phone: str
    caller_name: str
    status: BookingStatus
    amount_paise: int
    hold_expires_at: datetime | None
    idempotency_key: str | None
    created_at: datetime


class CancelRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=1000, examples=["Plans changed"])
