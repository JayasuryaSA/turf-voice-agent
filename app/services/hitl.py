"""Telegram HITL actions: refund approval/denial and escalation follow-up."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SessionLocal
from app.core.errors import AppError
from app.db.models import (
    Booking,
    BookingStatus,
    EscalationRequest,
    EscalationStatus,
    Payment,
    PaymentStatus,
    RefundRequest,
    RefundStatus,
)


class RazorpayRefundClient(Protocol):
    def refund(self, payment_id: str, data: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(slots=True, frozen=True)
class RefundActionResult:
    refund: RefundRequest
    booking: Booking
    changed: bool


def _refund_client(client: RazorpayRefundClient | None) -> RazorpayRefundClient:
    if client is not None:
        return client
    import razorpay  # type: ignore[import-untyped]

    from app.core.config import settings

    refund_client: RazorpayRefundClient = razorpay.Client(
        auth=(
            settings.razorpay_key_id.get_secret_value(),
            settings.razorpay_key_secret.get_secret_value(),
        )
    ).payment
    return refund_client


async def approve_refund(
    session: AsyncSession,
    *,
    refund_id: UUID,
    refund_client: RazorpayRefundClient | None = None,
    now: datetime | None = None,
) -> RefundActionResult:
    current = now or datetime.now(UTC)
    if current.tzinfo is None or current.utcoffset() is None:
        raise AppError(400, "now must be timezone-aware", "naive_datetime")

    async with session.begin():
        refund = await session.scalar(
            select(RefundRequest).where(RefundRequest.id == refund_id).with_for_update()
        )
        if refund is None:
            raise AppError(404, "Refund request not found", "refund_not_found")

        booking = await session.scalar(
            select(Booking).where(Booking.id == refund.booking_id).with_for_update()
        )
        if booking is None:
            raise AppError(404, "Booking not found", "booking_not_found")

        if refund.status == RefundStatus.APPROVED:
            return RefundActionResult(refund=refund, booking=booking, changed=False)
        if refund.status != RefundStatus.PENDING_ADMIN:
            raise AppError(409, "Refund request is not pending", "refund_not_pending")

        payment = await session.scalar(
            select(Payment)
            .where(Payment.booking_id == booking.id, Payment.status == PaymentStatus.CAPTURED)
            .order_by(Payment.created_at.desc())
            .with_for_update()
        )
        if payment is None or not payment.razorpay_payment_id:
            raise AppError(409, "No captured payment to refund", "payment_not_captured")

        client = _refund_client(refund_client)
        # Idempotent on Razorpay side when retried with same context? We guard by our DB state;
        # only pending_admin triggers a refund call.
        # The SDK does blocking HTTP; a worker thread keeps the event loop free for other calls.
        await asyncio.to_thread(
            client.refund, payment.razorpay_payment_id, {"amount": payment.amount_paise}
        )

        payment.status = PaymentStatus.REFUNDED
        refund.status = RefundStatus.APPROVED
        booking.status = BookingStatus.CANCELLED
        booking.hold_expires_at = None
        await session.flush()
        return RefundActionResult(refund=refund, booking=booking, changed=True)


async def deny_refund(session: AsyncSession, *, refund_id: UUID) -> RefundActionResult:
    async with session.begin():
        refund = await session.scalar(
            select(RefundRequest).where(RefundRequest.id == refund_id).with_for_update()
        )
        if refund is None:
            raise AppError(404, "Refund request not found", "refund_not_found")
        booking = await session.scalar(select(Booking).where(Booking.id == refund.booking_id))
        if booking is None:
            raise AppError(404, "Booking not found", "booking_not_found")

        if refund.status == RefundStatus.DENIED:
            return RefundActionResult(refund=refund, booking=booking, changed=False)
        if refund.status != RefundStatus.PENDING_ADMIN:
            raise AppError(409, "Refund request is not pending", "refund_not_pending")

        refund.status = RefundStatus.DENIED
        await session.flush()
        return RefundActionResult(refund=refund, booking=booking, changed=True)


async def set_escalation_status(
    session: AsyncSession, *, escalation_id: UUID, status: EscalationStatus
) -> tuple[EscalationRequest, bool]:
    async with session.begin():
        escalation = await session.scalar(
            select(EscalationRequest)
            .where(EscalationRequest.id == escalation_id)
            .with_for_update()
        )
        if escalation is None:
            raise AppError(404, "Escalation not found", "escalation_not_found")
        if escalation.status == status:
            return escalation, False
        escalation.status = status
        await session.flush()
        return escalation, True


async def record_telegram_message(
    model: type[EscalationRequest] | type[RefundRequest], row_id: UUID, message_id: int
) -> None:
    """Remember which Telegram message belongs to a row.

    Runs after the reply was sent, so the request's own session is gone: it opens its own.
    """
    async with SessionLocal() as session, session.begin():
        await session.execute(
            update(model).where(model.id == row_id).values(telegram_message_id=message_id)
        )
