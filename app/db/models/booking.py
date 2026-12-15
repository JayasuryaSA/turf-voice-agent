from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.db.models.common import CreatedAt, pg_enum


class BookingStatus(StrEnum):
    HELD = "held"
    PENDING_PAYMENT = "pending_payment"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class Booking(CreatedAt, Base):
    """held -> pending_payment -> confirmed -> cancelled

    held and pending_payment both become expired when not paid in time.
    """

    __tablename__ = "booking"
    __table_args__ = (
        Index(None, "facility_sport_id", "slot_start_at"),
        CheckConstraint("amount_paise >= 0", name="amount_not_negative"),
        # An unpaid booking with no deadline would block its slot forever.
        CheckConstraint(
            "status NOT IN ('held', 'pending_payment') OR hold_expires_at IS NOT NULL",
            name="unpaid_has_expiry",
        ),
    )

    # Random ids: nobody can guess another caller's booking by counting up.
    id: Mapped[UUID] = mapped_column(
        primary_key=True, default=uuid4, server_default=func.gen_random_uuid()
    )
    slot_id: Mapped[int] = mapped_column(ForeignKey("slot.id"), index=True)
    facility_sport_id: Mapped[int] = mapped_column(ForeignKey("facility_sport.id"))
    # Copied from the slot so a booking can be read on its own.
    slot_start_at: Mapped[datetime]
    slot_end_at: Mapped[datetime]
    caller_phone: Mapped[str] = mapped_column(String(20), index=True)
    caller_name: Mapped[str] = mapped_column(String(120))
    status: Mapped[BookingStatus] = mapped_column(
        pg_enum(BookingStatus, "booking_status"), server_default=BookingStatus.HELD.value
    )
    # The price at the time of booking; later price changes must not rewrite it.
    amount_paise: Mapped[int]
    hold_expires_at: Mapped[datetime | None]
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    # SQLAlchemy reserves the name "metadata", so the attribute is "meta".
    meta: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
