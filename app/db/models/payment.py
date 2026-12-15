from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.db.models.common import CreatedAt, pg_enum


class PaymentStatus(StrEnum):
    CREATED = "created"
    CAPTURED = "captured"
    FAILED = "failed"
    REFUNDED = "refunded"


class Payment(CreatedAt, Base):
    __tablename__ = "payment"
    __table_args__ = (CheckConstraint("amount_paise >= 0", name="amount_not_negative"),)

    id: Mapped[UUID] = mapped_column(
        primary_key=True, default=uuid4, server_default=func.gen_random_uuid()
    )
    booking_id: Mapped[UUID] = mapped_column(ForeignKey("booking.id"), index=True)
    # Nullable: which Razorpay id exists when the link is created is settled on Day 6.
    razorpay_order_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    razorpay_payment_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    amount_paise: Mapped[int]
    status: Mapped[PaymentStatus] = mapped_column(
        pg_enum(PaymentStatus, "payment_status"), server_default=PaymentStatus.CREATED.value
    )
    webhook_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
