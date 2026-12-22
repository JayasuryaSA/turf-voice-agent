"""Read models for admin/public HTTP views, plus the cancel-request write."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.models import (
    Booking,
    BookingStatus,
    EscalationRequest,
    EscalationStatus,
    FacilitySport,
    RefundRequest,
    RefundStatus,
    Slot,
    Sport,
)
from app.services.slots import LOCAL_TZ


async def get_booking(session: AsyncSession, booking_id: UUID) -> Booking:
    booking = await session.scalar(select(Booking).where(Booking.id == booking_id))
    if booking is None:
        raise AppError(404, "Booking not found", "booking_not_found")
    return booking


async def list_bookings_for_phone(session: AsyncSession, *, phone: str) -> list[Booking]:
    return list(
        (
            await session.scalars(
                select(Booking)
                .where(Booking.caller_phone == phone)
                .order_by(Booking.created_at.desc())
            )
        ).all()
    )


async def list_bookings(
    session: AsyncSession,
    *,
    on_date: date | None,
    facility_id: int | None,
    sport_slug: str | None,
) -> list[Booking]:
    query = (
        select(Booking)
        .join(Slot, Booking.slot_id == Slot.id)
        .join(FacilitySport, Booking.facility_sport_id == FacilitySport.id)
        .join(Sport, FacilitySport.sport_id == Sport.id)
    )
    if on_date is not None:
        start = datetime.combine(on_date, time.min, tzinfo=LOCAL_TZ)
        end = datetime.combine(on_date + timedelta(days=1), time.min, tzinfo=LOCAL_TZ)
        query = query.where(Booking.slot_start_at >= start, Booking.slot_start_at < end)
    if facility_id is not None:
        query = query.where(Slot.facility_id == facility_id)
    if sport_slug is not None:
        query = query.where(Sport.slug == sport_slug)
    return list((await session.scalars(query.order_by(Booking.slot_start_at))).all())


async def list_escalations(
    session: AsyncSession, *, status: EscalationStatus | None
) -> list[EscalationRequest]:
    query = select(EscalationRequest)
    if status is not None:
        query = query.where(EscalationRequest.status == status)
    return list((await session.scalars(query.order_by(EscalationRequest.created_at))).all())


async def resolve_escalation(
    session: AsyncSession, escalation_id: UUID, status: EscalationStatus
) -> EscalationRequest:
    async with session.begin():
        escalation = await session.scalar(
            select(EscalationRequest)
            .where(EscalationRequest.id == escalation_id)
            .with_for_update()
        )
        if escalation is None:
            raise AppError(404, "Escalation not found", "escalation_not_found")
        escalation.status = status
        await session.flush()
    return escalation


async def create_escalation(
    session: AsyncSession,
    *,
    caller_phone: str | None,
    reason: str,
    summary: str,
    transcript_snippet: list[dict[str, str]],
) -> EscalationRequest:
    async with session.begin():
        escalation = EscalationRequest(
            caller_phone=caller_phone,
            reason=reason,
            summary=summary,
            transcript_snippet=transcript_snippet,
        )
        session.add(escalation)
        await session.flush()
    return escalation


async def list_refunds(session: AsyncSession) -> list[RefundRequest]:
    return list(
        (await session.scalars(select(RefundRequest).order_by(RefundRequest.created_at))).all()
    )


async def request_cancellation(
    session: AsyncSession, *, booking_id: UUID, reason: str
) -> tuple[RefundRequest, Booking, bool]:
    """Create one live refund request; a second call returns the first one.

    No money moves here — a human approves the refund from Telegram.
    Returns (refund, booking, created).
    """
    async with session.begin():
        booking = await session.scalar(
            select(Booking).where(Booking.id == booking_id).with_for_update()
        )
        if booking is None:
            raise AppError(404, "Booking not found", "booking_not_found")
        if booking.status != BookingStatus.CONFIRMED:
            raise AppError(409, "Only confirmed bookings can be cancelled", "booking_not_confirmed")

        existing = await session.scalar(
            select(RefundRequest).where(
                RefundRequest.booking_id == booking_id,
                RefundRequest.status != RefundStatus.DENIED,
            )
        )
        if existing is not None:
            return existing, booking, False

        refund = RefundRequest(booking_id=booking_id, reason=reason)
        session.add(refund)
        try:
            await session.flush()
        except IntegrityError:
            # Two cancel requests raced; the unique partial index picks a winner.
            raced = await session.scalar(
                select(RefundRequest).where(
                    RefundRequest.booking_id == booking_id,
                    or_(
                        RefundRequest.status == RefundStatus.PENDING_ADMIN,
                        RefundRequest.status == RefundStatus.APPROVED,
                    ),
                )
            )
            if raced is not None:
                return raced, booking, False
            raise AppError(409, "Refund request already exists", "refund_request_exists") from None
        return refund, booking, True
