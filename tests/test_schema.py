"""Rules the database itself enforces. Needs the Docker database with migrations applied.

Nothing is committed, so no test rows are left behind.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SessionLocal, engine
from app.db.models import (
    Booking,
    Facility,
    FacilityKind,
    FacilitySport,
    RefundRequest,
    RefundStatus,
    Slot,
    Sport,
)

START = datetime(2030, 1, 1, 13, 0, tzinfo=UTC)


def run_and_roll_back(scenario: Callable[[AsyncSession], Awaitable[None]]) -> None:
    async def main() -> None:
        try:
            async with SessionLocal() as session:
                await scenario(session)
        finally:
            await engine.dispose()  # connections cannot outlive this event loop

    asyncio.run(main())


async def add_ground_with_slot(session: AsyncSession) -> tuple[FacilitySport, Slot]:
    slug = f"test-{uuid4().hex[:8]}"
    facility = Facility(
        slug=slug, name="Test", kind=FacilityKind.GROUND, open_hours={}, price_per_slot_paise=100
    )
    sport = Sport(slug=slug, name="Test")
    session.add_all([facility, sport])
    await session.flush()

    link = FacilitySport(facility_id=facility.id, sport_id=sport.id)
    slot = Slot(facility_id=facility.id, start_at=START, end_at=START + timedelta(hours=1))
    session.add_all([link, slot])
    await session.flush()
    return link, slot


def held_booking(link: FacilitySport, slot: Slot, expires: datetime | None) -> Booking:
    return Booking(
        slot_id=slot.id,
        facility_sport_id=link.id,
        slot_start_at=slot.start_at,
        slot_end_at=slot.end_at,
        caller_phone="+910000000000",
        caller_name="Test",
        amount_paise=100,
        hold_expires_at=expires,
    )


def test_a_facility_has_one_slot_row_per_hour() -> None:
    async def scenario(session: AsyncSession) -> None:
        _, slot = await add_ground_with_slot(session)
        session.add(Slot(facility_id=slot.facility_id, start_at=slot.start_at, end_at=slot.end_at))
        with pytest.raises(IntegrityError, match="uq_slot_facility_id_start_at"):
            await session.flush()

    run_and_roll_back(scenario)


def test_an_unpaid_booking_needs_a_deadline() -> None:
    async def scenario(session: AsyncSession) -> None:
        link, slot = await add_ground_with_slot(session)
        session.add(held_booking(link, slot, expires=None))
        with pytest.raises(IntegrityError, match="ck_booking_unpaid_has_expiry"):
            await session.flush()

    run_and_roll_back(scenario)


def test_a_booking_has_one_live_refund_request() -> None:
    async def scenario(session: AsyncSession) -> None:
        link, slot = await add_ground_with_slot(session)
        booking = held_booking(link, slot, expires=START)
        session.add(booking)
        await session.flush()

        # A denied request does not block asking again.
        session.add(RefundRequest(booking_id=booking.id, reason="a", status=RefundStatus.DENIED))
        session.add(RefundRequest(booking_id=booking.id, reason="b"))
        await session.flush()

        session.add(RefundRequest(booking_id=booking.id, reason="c"))
        with pytest.raises(IntegrityError, match="uq_refund_request_live_booking"):
            await session.flush()

    run_and_roll_back(scenario)
