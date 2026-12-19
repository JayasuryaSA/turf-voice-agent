"""Availability service tests (real Postgres, rolled back).

Covers: empty day, fully booked, partially booked, expired holds not counted,
and ground time-exclusivity (football 7pm blocks cricket 7pm).
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SessionLocal, engine
from app.db.models import Booking, BookingStatus, Facility, FacilityKind, FacilitySport, Slot, Sport
from app.services.slots import list_available

# India local time (UTC+05:30, no DST) — matches the service.
LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))
DAY = date(2030, 1, 7)  # a Monday
OPEN_HOURS = {d: "06:00-09:00" for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
# 06:00-09:00 local = 3 one-hour windows: 06:00, 07:00, 08:00
WINDOW_STARTS = [
    datetime(2030, 1, 7, 6, 0, tzinfo=LOCAL_TZ),
    datetime(2030, 1, 7, 7, 0, tzinfo=LOCAL_TZ),
    datetime(2030, 1, 7, 8, 0, tzinfo=LOCAL_TZ),
]


def run_and_roll_back(scenario: Callable[[AsyncSession], Awaitable[None]]) -> None:
    async def main() -> None:
        try:
            async with SessionLocal() as session:
                await scenario(session)
        finally:
            await engine.dispose()

    asyncio.run(main())


async def seed_ground(
    session: AsyncSession,
    *,
    cricket_max_parallel: int = 1,
    open_hours: dict[str, str] | None = None,
) -> dict[str, object]:
    """A ground that offers football and cricket (ground => time-exclusive across sports)."""
    slug = f"g-{uuid4().hex[:8]}"
    facility = Facility(
        slug=slug,
        name="Ground",
        kind=FacilityKind.GROUND,
        open_hours=open_hours or OPEN_HOURS,
        price_per_slot_paise=100_00,
    )
    football = Sport(slug=f"football-{slug}", name="Football")
    cricket = Sport(slug=f"cricket-{slug}", name="Cricket")
    session.add_all([facility, football, cricket])
    await session.flush()

    football_link = FacilitySport(facility_id=facility.id, sport_id=football.id, max_parallel=1)
    cricket_link = FacilitySport(
        facility_id=facility.id, sport_id=cricket.id, max_parallel=cricket_max_parallel
    )
    session.add_all([football_link, cricket_link])
    await session.flush()
    return {
        "facility": facility,
        "football": football,
        "cricket": cricket,
        "football_link": football_link,
        "cricket_link": cricket_link,
    }


async def add_slot(session: AsyncSession, facility_id: int, start_at: datetime) -> Slot:
    slot = Slot(facility_id=facility_id, start_at=start_at, end_at=start_at + timedelta(hours=1))
    session.add(slot)
    await session.flush()
    return slot


def make_booking(
    *,
    slot: Slot,
    link: FacilitySport,
    status: BookingStatus,
    hold_expires_at: datetime | None,
) -> Booking:
    return Booking(
        slot_id=slot.id,
        facility_sport_id=link.id,
        slot_start_at=slot.start_at,
        slot_end_at=slot.end_at,
        caller_phone="+910000000000",
        caller_name="Test",
        status=status,
        amount_paise=100_00,
        hold_expires_at=hold_expires_at,
    )


def test_empty_day_returns_all_windows() -> None:
    async def scenario(session: AsyncSession) -> None:
        ctx = await seed_ground(session)
        facility: Facility = ctx["facility"]  # type: ignore[assignment]
        football: Sport = ctx["football"]  # type: ignore[assignment]

        offers = await list_available(
            session, facility_id=facility.id, sport_slug=football.slug, day=DAY
        )

        assert [o.start_at for o in offers] == WINDOW_STARTS
        assert all(o.remaining_capacity == 1 for o in offers)
        assert all(o.price_per_slot_paise == 100_00 for o in offers)

    run_and_roll_back(scenario)


def test_fully_booked_hides_window() -> None:
    async def scenario(session: AsyncSession) -> None:
        ctx = await seed_ground(session)
        facility: Facility = ctx["facility"]  # type: ignore[assignment]
        football: Sport = ctx["football"]  # type: ignore[assignment]
        football_link: FacilitySport = ctx["football_link"]  # type: ignore[assignment]

        slot_7 = await add_slot(session, facility.id, WINDOW_STARTS[1])  # 07:00 booked
        session.add(
            make_booking(
                slot=slot_7,
                link=football_link,
                status=BookingStatus.CONFIRMED,
                hold_expires_at=None,
            )
        )
        await session.flush()

        offers = await list_available(
            session, facility_id=facility.id, sport_slug=football.slug, day=DAY
        )

        assert [o.start_at for o in offers] == [WINDOW_STARTS[0], WINDOW_STARTS[2]]

    run_and_roll_back(scenario)


def test_partially_booked_shows_remaining_capacity() -> None:
    async def scenario(session: AsyncSession) -> None:
        # Cricket allows 2 parallel bookings in the same hour.
        ctx = await seed_ground(session, cricket_max_parallel=2)
        facility: Facility = ctx["facility"]  # type: ignore[assignment]
        cricket: Sport = ctx["cricket"]  # type: ignore[assignment]
        cricket_link: FacilitySport = ctx["cricket_link"]  # type: ignore[assignment]

        slot_7 = await add_slot(session, facility.id, WINDOW_STARTS[1])
        session.add(
            make_booking(
                slot=slot_7,
                link=cricket_link,
                status=BookingStatus.CONFIRMED,
                hold_expires_at=None,
            )
        )
        await session.flush()

        offers = await list_available(
            session, facility_id=facility.id, sport_slug=cricket.slug, day=DAY
        )

        by_start = {o.start_at: o for o in offers}
        assert by_start[WINDOW_STARTS[1]].remaining_capacity == 1  # 2 max - 1 confirmed
        assert by_start[WINDOW_STARTS[0]].remaining_capacity == 2

    run_and_roll_back(scenario)


def test_expired_hold_does_not_block() -> None:
    async def scenario(session: AsyncSession) -> None:
        ctx = await seed_ground(session)
        facility: Facility = ctx["facility"]  # type: ignore[assignment]
        football: Sport = ctx["football"]  # type: ignore[assignment]
        football_link: FacilitySport = ctx["football_link"]  # type: ignore[assignment]

        slot_7 = await add_slot(session, facility.id, WINDOW_STARTS[1])
        session.add(
            make_booking(
                slot=slot_7,
                link=football_link,
                status=BookingStatus.HELD,
                hold_expires_at=datetime(2030, 1, 7, 5, 0, tzinfo=LOCAL_TZ),  # expired
            )
        )
        await session.flush()

        # 06:30 local: after the hold expiry, but before the 07:00 window ends.
        offers = await list_available(
            session,
            facility_id=facility.id,
            sport_slug=football.slug,
            day=DAY,
            now=WINDOW_STARTS[1] - timedelta(minutes=30),
        )

        assert WINDOW_STARTS[1] in [o.start_at for o in offers]

    run_and_roll_back(scenario)


def test_ground_time_exclusivity_across_sports() -> None:
    async def scenario(session: AsyncSession) -> None:
        # Football 7pm blocks cricket 7pm on the same ground.
        ctx = await seed_ground(session)
        facility: Facility = ctx["facility"]  # type: ignore[assignment]
        football: Sport = ctx["football"]  # type: ignore[assignment]
        cricket: Sport = ctx["cricket"]  # type: ignore[assignment]
        football_link: FacilitySport = ctx["football_link"]  # type: ignore[assignment]

        slot_7 = await add_slot(session, facility.id, WINDOW_STARTS[1])
        session.add(
            make_booking(
                slot=slot_7,
                link=football_link,
                status=BookingStatus.CONFIRMED,
                hold_expires_at=None,
            )
        )
        await session.flush()

        football_offers = await list_available(
            session, facility_id=facility.id, sport_slug=football.slug, day=DAY
        )
        cricket_offers = await list_available(
            session, facility_id=facility.id, sport_slug=cricket.slug, day=DAY
        )

        assert WINDOW_STARTS[1] not in [o.start_at for o in football_offers]
        assert WINDOW_STARTS[1] not in [o.start_at for o in cricket_offers]
        # other windows still free for cricket
        assert WINDOW_STARTS[0] in [o.start_at for o in cricket_offers]

    run_and_roll_back(scenario)


def test_active_hold_blocks_window() -> None:
    async def scenario(session: AsyncSession) -> None:
        ctx = await seed_ground(session)
        facility: Facility = ctx["facility"]  # type: ignore[assignment]
        football: Sport = ctx["football"]  # type: ignore[assignment]
        football_link: FacilitySport = ctx["football_link"]  # type: ignore[assignment]

        slot_7 = await add_slot(session, facility.id, WINDOW_STARTS[1])
        session.add(
            make_booking(
                slot=slot_7,
                link=football_link,
                status=BookingStatus.HELD,
                hold_expires_at=WINDOW_STARTS[1] + timedelta(minutes=30),  # still active
            )
        )
        await session.flush()

        offers = await list_available(
            session,
            facility_id=facility.id,
            sport_slug=football.slug,
            day=DAY,
            now=WINDOW_STARTS[1] - timedelta(minutes=30),  # 06:30 local, same day
        )

        assert WINDOW_STARTS[1] not in [o.start_at for o in offers]

    run_and_roll_back(scenario)


def test_full_day_generates_twenty_four_windows() -> None:
    async def scenario(session: AsyncSession) -> None:
        ctx = await seed_ground(session, open_hours={"mon": "00:00-24:00"})
        facility: Facility = ctx["facility"]  # type: ignore[assignment]
        football: Sport = ctx["football"]  # type: ignore[assignment]

        offers = await list_available(
            session,
            facility_id=facility.id,
            sport_slug=football.slug,
            day=DAY,
            now=datetime(2029, 1, 1, tzinfo=UTC),
        )

        assert len(offers) == 24
        assert offers[0].start_at == datetime(2030, 1, 7, 0, 0, tzinfo=LOCAL_TZ)
        assert offers[-1].start_at == datetime(2030, 1, 7, 23, 0, tzinfo=LOCAL_TZ)
        assert offers[-1].end_at == datetime(2030, 1, 8, 0, 0, tzinfo=LOCAL_TZ)

    run_and_roll_back(scenario)
