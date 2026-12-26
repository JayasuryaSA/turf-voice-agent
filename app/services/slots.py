"""Availability: which 1-hour windows can still be booked.

A ground is time-exclusive across sports (football 7pm blocks cricket 7pm).
A court can host only the sports linked to it, but the same hour is still one
shared slot row — so cross-sport exclusivity is enforced the same way.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.models import Booking, BookingStatus, Facility, FacilitySport, Slot, Sport

# Open hours are local wall-clock times. Single-location demo; India (UTC+05:30, no DST).
LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))


def format_slot(start_at: datetime) -> str:
    """A slot start the way a caller reads it, in local time: "Sunday 27 December, 4 PM"."""
    local = start_at.astimezone(LOCAL_TZ)
    clock = local.strftime("%I:%M %p" if local.minute else "%I %p").lstrip("0")
    return f"{local:%A} {local.day} {local:%B}, {clock}"


@dataclass(slots=True)
class SlotOffer:
    start_at: datetime
    end_at: datetime
    remaining_capacity: int
    price_per_slot_paise: int


def _parse_hhmm(value: str, *, allow_24: bool = False) -> time:
    """Parse an HH:00 boundary. `24:00` is allowed only as a closing time."""
    try:
        hour_s, minute_s = value.split(":", 1)
        hour, minute = int(hour_s), int(minute_s)
        if minute != 0:
            raise ValueError("slots must start and end on the hour")
        if hour == 24 and allow_24:
            return time(hour=0, minute=0)
        if not 0 <= hour <= 23:
            raise ValueError("hour out of range")
        return time(hour=hour, minute=minute)
    except Exception as exc:  # noqa: BLE001 - bad data becomes a clear error
        raise AppError(500, f"Invalid open_hours time {value!r}", "invalid_open_hours") from exc


def _windows_for_day(open_hours: dict[str, str], day: date) -> list[tuple[datetime, datetime]]:
    key = day.strftime("%a").lower()  # mon/tue/...
    window = open_hours.get(key)
    if not window:
        return []
    try:
        start_s, end_s = window.split("-", 1)
    except ValueError as exc:
        raise AppError(500, f"Invalid open_hours window {window!r}", "invalid_open_hours") from exc

    start_t = _parse_hhmm(start_s)
    end_t = _parse_hhmm(end_s, allow_24=True)
    # "24:00" means midnight at the end of the day, not 00:00 on the same day.
    end_day = day + timedelta(days=1) if end_s == "24:00" else day
    start_dt = datetime.combine(day, start_t, tzinfo=LOCAL_TZ)
    end_dt = datetime.combine(end_day, end_t, tzinfo=LOCAL_TZ)
    if end_dt <= start_dt:
        raise AppError(500, f"Open hours end must be after start: {window!r}", "invalid_open_hours")

    windows: list[tuple[datetime, datetime]] = []
    cursor = start_dt
    while cursor + timedelta(hours=1) <= end_dt:
        nxt = cursor + timedelta(hours=1)
        windows.append((cursor, nxt))
        cursor = nxt
    return windows


def _live_booking_condition(now: datetime) -> Any:
    # Confirmed bookings always block. Held/pending_payment block only until expiry.
    return or_(
        Booking.status == BookingStatus.CONFIRMED,
        and_(
            Booking.status.in_([BookingStatus.HELD, BookingStatus.PENDING_PAYMENT]),
            Booking.hold_expires_at.is_not(None),
            Booking.hold_expires_at > now,
        ),
    )


async def list_available(
    session: AsyncSession,
    *,
    facility_id: int,
    sport_slug: str,
    day: date,
    now: datetime | None = None,
) -> list[SlotOffer]:
    """Return available 1-hour windows for a facility+sport on a local date.

    A window is available when remaining_capacity > 0. Expired holds do not count.
    For a ground (and in practice any shared facility), a booking for a different
    sport in the same hour blocks the hour entirely.
    """
    current_time = now or datetime.now(UTC)

    facility = await session.scalar(
        select(Facility).where(Facility.id == facility_id, Facility.is_active.is_(True))
    )
    if facility is None:
        raise AppError(404, "Facility not found", "facility_not_found")

    sport = await session.scalar(
        select(Sport).where(Sport.slug == sport_slug, Sport.is_active.is_(True))
    )
    if sport is None:
        raise AppError(404, "Sport not found", "sport_not_found")

    link = await session.scalar(
        select(FacilitySport).where(
            FacilitySport.facility_id == facility.id,
            FacilitySport.sport_id == sport.id,
            FacilitySport.is_active.is_(True),
        )
    )
    if link is None:
        raise AppError(404, "Sport is not available at this facility", "facility_sport_not_found")

    windows = _windows_for_day(facility.open_hours, day)
    if not windows:
        return []

    window_starts = [start for start, _ in windows]

    # Find slot rows that already exist for these windows (a missing row means no bookings yet).
    slot_rows = (
        await session.execute(
            select(Slot.id, Slot.start_at).where(
                Slot.facility_id == facility.id,
                Slot.start_at.in_(window_starts),
            )
        )
    ).all()
    slot_id_by_start: dict[datetime, int] = {start_at: slot_id for slot_id, start_at in slot_rows}

    # Count live bookings per slot, split into "this sport" vs "other sports on same facility".
    used_this_sport: dict[int, int] = {}
    used_other_sport: dict[int, int] = {}
    if slot_id_by_start:
        slot_ids = list(slot_id_by_start.values())
        rows = (
            await session.execute(
                select(
                    Booking.slot_id,
                    Booking.facility_sport_id,
                    func.count(Booking.id),
                )
                .where(Booking.slot_id.in_(slot_ids), _live_booking_condition(current_time))
                .group_by(Booking.slot_id, Booking.facility_sport_id)
            )
        ).all()
        for booked_slot_id, facility_sport_id, count in rows:
            n = int(count)
            if facility_sport_id == link.id:
                used_this_sport[booked_slot_id] = used_this_sport.get(booked_slot_id, 0) + n
            else:
                used_other_sport[booked_slot_id] = used_other_sport.get(booked_slot_id, 0) + n

    offers: list[SlotOffer] = []
    for start_at, end_at in windows:
        # Don't offer windows that have already started.
        if end_at <= current_time:
            continue
        existing_slot_id = slot_id_by_start.get(start_at)
        if existing_slot_id is None:
            remaining = link.max_parallel
        elif used_other_sport.get(existing_slot_id, 0) > 0:
            # Another sport already occupies this facility-hour (ground/court exclusivity).
            remaining = 0
        else:
            remaining = max(0, link.max_parallel - used_this_sport.get(existing_slot_id, 0))

        if remaining > 0:
            offers.append(
                SlotOffer(
                    start_at=start_at,
                    end_at=end_at,
                    remaining_capacity=remaining,
                    price_per_slot_paise=facility.price_per_slot_paise,
                )
            )
    return offers
