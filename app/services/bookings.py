"""Booking holds: capacity is re-checked under a lock, never before it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.models import (
    Booking,
    BookingStatus,
    Facility,
    FacilitySport,
    Payment,
    PaymentStatus,
    Slot,
    Sport,
)
from app.services.slots import LOCAL_TZ, _live_booking_condition, _windows_for_day

HOLD_MINUTES = 10


def _require_aware(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise AppError(400, f"{field} must be timezone-aware", "naive_datetime")


async def _expire_stale(session: AsyncSession, current: datetime) -> int:
    """Mark unpaid bookings past their deadline as expired; return the count."""
    result = await session.execute(
        update(Booking)
        .where(
            Booking.status.in_([BookingStatus.HELD, BookingStatus.PENDING_PAYMENT]),
            Booking.hold_expires_at.is_not(None),
            Booking.hold_expires_at <= current,
        )
        .values(status=BookingStatus.EXPIRED)
        .returning(Booking.id)
    )
    return len(result.all())


async def _lock_slot(
    session: AsyncSession, *, facility_id: int, start_at: datetime, end_at: datetime
) -> Slot:
    """Return the slot row for this hour, locked to this transaction.

    A missing row is inserted inside a savepoint. If two requests insert the
    same hour together, Postgres' unique constraint makes one wait and then
    fail; that request re-selects the winner's row and locks it instead.
    """
    slot = await session.scalar(
        select(Slot)
        .where(Slot.facility_id == facility_id, Slot.start_at == start_at)
        .with_for_update()
    )
    if slot is not None:
        return slot

    candidate = Slot(facility_id=facility_id, start_at=start_at, end_at=end_at)
    try:
        async with session.begin_nested():
            session.add(candidate)
            await session.flush()
    except IntegrityError:
        slot = await session.scalar(
            select(Slot)
            .where(Slot.facility_id == facility_id, Slot.start_at == start_at)
            .with_for_update()
        )
        if slot is None:
            raise AppError(500, "Could not lock slot", "slot_lock_failed") from None
        return slot
    # We created this row; no other transaction can hold it until we commit.
    return candidate


async def hold_slot(
    session: AsyncSession,
    *,
    facility_sport_id: int,
    start_at: datetime,
    caller_phone: str,
    caller_name: str,
    idempotency_key: str,
    now: datetime | None = None,
) -> Booking:
    """Hold one hour for payment. Exactly one of N racing callers can win."""
    current = now or datetime.now(UTC)
    _require_aware(current, "now")
    _require_aware(start_at, "start_at")
    if start_at.minute or start_at.second or start_at.microsecond:
        raise AppError(400, "Slots start on the hour", "invalid_slot_boundary")
    if not idempotency_key or len(idempotency_key) > 255:
        raise AppError(400, "Invalid idempotency key", "invalid_idempotency_key")

    end_at = start_at + timedelta(hours=1)

    async with session.begin():
        # Expire stale rows here too: availability filters them by deadline,
        # but a late webhook would still see HELD and confirm them.
        await _expire_stale(session, current)

        # A retry with the same key returns the original booking, without
        # consuming another seat.
        existing = await session.scalar(
            select(Booking).where(Booking.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing

        link = await session.scalar(
            select(FacilitySport).where(
                FacilitySport.id == facility_sport_id,
                FacilitySport.is_active.is_(True),
            )
        )
        if link is None:
            raise AppError(404, "Facility/sport link not found", "facility_sport_not_found")

        facility = await session.scalar(
            select(Facility).where(
                Facility.id == link.facility_id,
                Facility.is_active.is_(True),
            )
        )
        sport = await session.scalar(
            select(Sport).where(Sport.id == link.sport_id, Sport.is_active.is_(True))
        )
        if facility is None or sport is None:
            raise AppError(404, "Facility or sport not found", "facility_or_sport_not_found")

        local_start = start_at.astimezone(LOCAL_TZ)
        windows = _windows_for_day(facility.open_hours, local_start.date())
        if not any(window_start == start_at for window_start, _ in windows):
            raise AppError(409, "Slot is outside opening hours", "outside_open_hours")
        if end_at <= current:
            raise AppError(409, "Slot has already ended", "slot_in_past")

        # This row is the mutex for the facility-hour. Lock it before counting.
        slot = await _lock_slot(
            session, facility_id=link.facility_id, start_at=start_at, end_at=end_at
        )
        live = _live_booking_condition(current)

        same_sport = await session.scalar(
            select(func.count(Booking.id)).where(
                Booking.slot_id == slot.id,
                Booking.facility_sport_id == link.id,
                live,
            )
        )
        other_sport = await session.scalar(
            select(func.count(Booking.id)).where(
                Booking.slot_id == slot.id,
                Booking.facility_sport_id != link.id,
                live,
            )
        )
        used = int(same_sport or 0)
        blocked = int(other_sport or 0)

        if blocked > 0:
            raise AppError(409, "Slot is occupied by another sport", "slot_time_exclusive")
        if used >= int(link.max_parallel):
            raise AppError(409, "Slot is fully booked", "slot_unavailable")

        booking = Booking(
            slot_id=slot.id,
            facility_sport_id=link.id,
            slot_start_at=start_at,
            slot_end_at=end_at,
            caller_phone=caller_phone,
            caller_name=caller_name,
            status=BookingStatus.HELD,
            amount_paise=facility.price_per_slot_paise,
            hold_expires_at=current + timedelta(minutes=HOLD_MINUTES),
            idempotency_key=idempotency_key,
        )
        try:
            async with session.begin_nested():
                session.add(booking)
                await session.flush()
        except IntegrityError:
            raced = await session.scalar(
                select(Booking).where(Booking.idempotency_key == idempotency_key)
            )
            if raced is None:
                raise AppError(500, "Could not create booking", "booking_create_failed") from None
            return raced
        return booking


async def expire_stale_holds(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Mark unpaid holds as expired. Returns how many bookings changed."""
    current = now or datetime.now(UTC)
    _require_aware(current, "now")

    async with session.begin():
        return await _expire_stale(session, current)


async def confirm_after_payment(
    session: AsyncSession, *, payment_id: UUID, now: datetime | None = None
) -> Booking:
    """Webhook-only path: a captured payment confirms its booking.

    Replaying the same payment returns the already-confirmed booking.
    """
    current = now or datetime.now(UTC)
    _require_aware(current, "now")
    async with session.begin():
        payment = await session.scalar(
            select(Payment).where(Payment.id == payment_id).with_for_update()
        )
        if payment is None:
            raise AppError(404, "Payment not found", "payment_not_found")
        if payment.status != PaymentStatus.CAPTURED:
            raise AppError(409, "Payment is not captured", "payment_not_captured")

        booking = await session.scalar(
            select(Booking).where(Booking.id == payment.booking_id).with_for_update()
        )
        if booking is None:
            raise AppError(404, "Booking not found", "booking_not_found")
        if booking.status == BookingStatus.CONFIRMED:
            return booking
        if booking.hold_expires_at is not None and booking.hold_expires_at <= current:
            raise AppError(409, "Booking hold has expired", "hold_expired")
        if booking.status not in (BookingStatus.HELD, BookingStatus.PENDING_PAYMENT):
            raise AppError(409, "Booking can no longer be confirmed", "booking_not_confirmable")
        if int(payment.amount_paise) != int(booking.amount_paise):
            raise AppError(409, "Payment amount does not match booking", "amount_mismatch")

        booking.status = BookingStatus.CONFIRMED
        booking.hold_expires_at = None  # Confirmed bookings never expire.
        await session.flush()
        return booking
