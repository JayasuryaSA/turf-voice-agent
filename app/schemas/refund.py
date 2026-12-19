from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.db.models.refund_request import RefundStatus


class RefundOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    booking_id: UUID
    reason: str
    status: RefundStatus
    telegram_message_id: int | None
    created_at: datetime
