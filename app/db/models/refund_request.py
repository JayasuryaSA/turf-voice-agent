from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, ForeignKey, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.db.models.common import CreatedAt, pg_enum


class RefundStatus(StrEnum):
    PENDING_ADMIN = "pending_admin"
    APPROVED = "approved"
    DENIED = "denied"


class RefundRequest(CreatedAt, Base):
    __tablename__ = "refund_request"
    __table_args__ = (
        # One live request per booking, so saying "cancel it" twice can never
        # end in two refunds. A denied request does not count.
        Index(
            "uq_refund_request_live_booking",
            "booking_id",
            unique=True,
            postgresql_where=text("status <> 'denied'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True, default=uuid4, server_default=func.gen_random_uuid()
    )
    booking_id: Mapped[UUID] = mapped_column(ForeignKey("booking.id"))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[RefundStatus] = mapped_column(
        pg_enum(RefundStatus, "refund_status"), server_default=RefundStatus.PENDING_ADMIN.value
    )
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
