"""Booking-hold tests (real Postgres, committed seed + cleanup).

The seed is committed because the concurrency case needs two independent
sessions to see the same facility at the same time. Every row created here is
deleted afterwards; the unique slugs keep tests isolated from one another.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select

from app.core.db import SessionLocal, engine
from app.core.errors import AppError
from app.db.models import (
    Booking,
    BookingStatus,
    Facility,
    FacilityKind,
    FacilitySport,
    Payment,
    PaymentStatus,
    Slot,
    Sport,
)
from app.services.bookings import confirm_after_payment, expire_stale_holds, hold_slot

LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))
START = datetime(2030, 1, 7, 7, 0, tzinfo=LOCAL_TZ)  # Monday 07:00 local
NOW = datetime(2030, 1, 7, 5, 0, tzinfo=LOCAL_TZ)
EARLIER = datetime(2030, 1, 7, 4, 0, tzinfo=LOCAL_TZ)
OPEN_HOURS = {d: "06:00-09:00" for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
FULL_DAY = {d: "00:00-24:00" for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
PRICE = 100_00


@dataclass(slots=True, frozen=True)
class SeededGround:
    facility_id: int
    football_slug: str
    football_link_id: int
    cricket_link_id: int
    sport_ids: tuple[int, int]


async def seed_committed(
    *, max_parallel: int = 1, open_hours: dict[str, str] | None = None
) -> SeededGround:
    """Create a ground + two sports in one committed transaction."""
    async with SessionLocal() as session:
        async with session.begin():
            slug = f"b-{uuid4().hex[:8]}"
            facility = Facility(
                slug=slug,
                name="Ground",
                kind=FacilityKind.GROUND,
                open_hours=open_hours or OPEN_HOURS,
                price_per_slot_paise=PRICE,
            )
            football = Sport(slug=f"fb-{slug}", name="Football")
            cricket = Sport(slug=f"cr-{slug}", name="Cricket")
            session.add_all([facility, football, cricket])
            await session.flush()

            football_link = FacilitySport(
                facility_id=facility.id, sport_id=football.id, max_parallel=1
            )
            cricket_link = FacilitySport(
                facility_id=facility.id, sport_id=cricket.id, max_parallel=max_parallel
            )
            session.add_all([football_link, cricket_link])
            await session.flush()

            return SeededGround(
                facility_id=facility.id,
                football_slug=football.slug,
                football_link_id=football_link.id,
                cricket_link_id=cricket_link.id,
                sport_ids=(football.id, cricket.id),
            )


async def delete_seeded_ground(ctx: SeededGround) -> None:
    """Remove everything this test created, in FK-safe order."""
    link_ids = [ctx.football_link_id, ctx.cricket_link_id]
    async with SessionLocal() as session:
        async with session.begin():
            booking_ids = select(Booking.id).where(Booking.facility_sport_id.in_(link_ids))
            await session.execute(delete(Payment).where(Payment.booking_id.in_(booking_ids)))
            await session.execute(delete(Booking).where(Booking.facility_sport_id.in_(link_ids)))
            await session.execute(delete(Slot).where(Slot.facility_id == ctx.facility_id))
            await session.execute(delete(FacilitySport).where(FacilitySport.id.in_(link_ids)))
            await session.execute(delete(Sport).where(Sport.id.in_(ctx.sport_ids)))
            await session.execute(delete(Facility).where(Facility.id == ctx.facility_id))


async def with_ground(
    scenario: Callable[[SeededGround], Awaitable[None]],
    *,
    max_parallel: int = 1,
    open_hours: dict[str, str] | None = None,
) -> None:
    ctx: SeededGround | None = None
    try:
        ctx = await seed_committed(max_parallel=max_parallel, open_hours=open_hours)
        await scenario(ctx)
    finally:
        if ctx is not None:
            await delete_seeded_ground(ctx)
        await engine.dispose()


async def do_hold(
    ctx: SeededGround,
    *,
    key: str,
    phone: str = "+910000000001",
    start: datetime = START,
    now: datetime = NOW,
) -> Booking:
    """One hold call, in its own session — like one HTTP request."""
    async with SessionLocal() as session:
        return await hold_slot(
            session,
            facility_sport_id=ctx.football_link_id,
            start_at=start,
            caller_phone=phone,
            caller_name="Caller",
            idempotency_key=key,
            now=now,
        )


def test_concurrent_holds_only_one_wins() -> None:
    async def attempt(ctx: SeededGround, n: int) -> tuple[str, str]:
        try:
            booking = await do_hold(ctx, key=f"race-{n}", phone=f"+91000000000{n}")
            return ("won", str(booking.id))
        except AppError as exc:
            return ("lost", exc.code)

    async def scenario(ctx: SeededGround) -> None:
        results = await asyncio.gather(attempt(ctx, 1), attempt(ctx, 2))

        assert sorted(outcome for outcome, _ in results) == ["lost", "won"]
        assert [code for outcome, code in results if outcome == "lost"] == ["slot_unavailable"]
        assert len([bid for outcome, bid in results if outcome == "won"]) == 1

        async with SessionLocal() as session:
            count = await session.scalar(
                select(func.count(Booking.id)).where(
                    Booking.facility_sport_id == ctx.football_link_id
                )
            )
        assert count == 1  # the last seat was consumed exactly once

    asyncio.run(with_ground(scenario, max_parallel=1))


def test_idempotent_hold_returns_same_booking() -> None:
    async def scenario(ctx: SeededGround) -> None:
        first = await do_hold(ctx, key="idem-1")
        second = await do_hold(ctx, key="idem-1")

        assert first.id == second.id
        async with SessionLocal() as session:
            count = await session.scalar(
                select(func.count(Booking.id)).where(Booking.idempotency_key == "idem-1")
            )
        assert count == 1

    asyncio.run(with_ground(scenario))


def test_expire_stale_holds_releases_slot() -> None:
    async def scenario(ctx: SeededGround) -> None:
        stale = await do_hold(ctx, key="stale-1", now=EARLIER)

        async with SessionLocal() as session:
            expired = await expire_stale_holds(session, now=NOW)
        assert expired == 1

        # The expired hold no longer consumes the only seat.
        fresh = await do_hold(ctx, key="fresh-1", now=NOW)
        assert fresh.id != stale.id

        async with SessionLocal() as session:
            expired_count = await session.scalar(
                select(func.count(Booking.id)).where(
                    Booking.facility_sport_id == ctx.football_link_id,
                    Booking.status == BookingStatus.EXPIRED,
                )
            )
        assert expired_count == 1

    asyncio.run(with_ground(scenario))


def test_hold_expires_stale_rows_itself() -> None:
    async def scenario(ctx: SeededGround) -> None:
        stale = await do_hold(ctx, key="auto-expire-1", now=EARLIER)
        fresh = await do_hold(ctx, key="auto-expire-2", now=NOW)
        assert fresh.id != stale.id

        async with SessionLocal() as session:
            old_status = await session.scalar(select(Booking.status).where(Booking.id == stale.id))
        assert old_status == BookingStatus.EXPIRED

    asyncio.run(with_ground(scenario))


def test_confirm_after_payment_is_idempotent() -> None:
    async def scenario(ctx: SeededGround) -> None:
        booking = await do_hold(ctx, key="pay-1")
        payment_id: UUID = uuid4()

        async with SessionLocal() as session:
            async with session.begin():
                session.add(
                    Payment(
                        id=payment_id,
                        booking_id=booking.id,
                        amount_paise=PRICE,
                        status=PaymentStatus.CAPTURED,
                    )
                )

        async with SessionLocal() as session:
            confirmed = await confirm_after_payment(session, payment_id=payment_id)
        assert confirmed.id == booking.id

        # A replayed webhook must not error or double-confirm.
        async with SessionLocal() as session:
            again = await confirm_after_payment(session, payment_id=payment_id)
        assert again.id == booking.id

        async with SessionLocal() as session:
            status = await session.scalar(select(Booking.status).where(Booking.id == booking.id))
            deadline = await session.scalar(
                select(Booking.hold_expires_at).where(Booking.id == booking.id)
            )
        assert status == BookingStatus.CONFIRMED
        assert deadline is None

    asyncio.run(with_ground(scenario))


def test_late_payment_cannot_confirm_expired_hold() -> None:
    async def scenario(ctx: SeededGround) -> None:
        booking = await do_hold(ctx, key="late-pay-1", now=EARLIER)
        payment_id = uuid4()

        async with SessionLocal() as session:
            async with session.begin():
                session.add(
                    Payment(
                        id=payment_id,
                        booking_id=booking.id,
                        amount_paise=PRICE,
                        status=PaymentStatus.CAPTURED,
                    )
                )

        async with SessionLocal() as session:
            with pytest.raises(AppError) as caught:
                await confirm_after_payment(session, payment_id=payment_id, now=NOW)
        assert caught.value.code == "hold_expired"

    asyncio.run(with_ground(scenario))


def test_hold_at_last_hour_of_full_day() -> None:
    last_hour = datetime(2030, 1, 7, 23, 0, tzinfo=LOCAL_TZ)
    next_midnight = datetime(2030, 1, 8, 0, 0, tzinfo=LOCAL_TZ)

    async def scenario(ctx: SeededGround) -> None:
        booking = await do_hold(ctx, key="midnight-1", start=last_hour)

        assert booking.slot_start_at == last_hour
        assert booking.slot_end_at == next_midnight

    asyncio.run(with_ground(scenario, open_hours=FULL_DAY))
