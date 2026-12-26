from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.payment import PaymentStatus


class PaymentLinkCreate(BaseModel):
    booking_id: UUID


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    booking_id: UUID
    razorpay_order_id: str | None = Field(
        description="Razorpay payment link id (plink_...) for this demo."
    )
    razorpay_payment_id: str | None
    amount_paise: int
    status: PaymentStatus
    short_url: str | None = None
    created_at: datetime
