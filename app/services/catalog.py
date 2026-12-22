"""Facility / sport / pricing administration. Routers stay thin."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.models import Facility, FacilitySport, Sport
from app.schemas.facility import FacilityCreate, FacilityUpdate
from app.schemas.facility_sport import PricingCreate, PricingUpdate
from app.schemas.sport import SportCreate, SportUpdate


async def list_facilities(session: AsyncSession, *, include_inactive: bool) -> list[Facility]:
    query = select(Facility)
    if not include_inactive:
        query = query.where(Facility.is_active.is_(True))
    return list((await session.scalars(query.order_by(Facility.id))).all())


async def create_facility(session: AsyncSession, payload: FacilityCreate) -> Facility:
    facility = Facility(**payload.model_dump())
    async with session.begin():
        session.add(facility)
        try:
            await session.flush()
        except IntegrityError as exc:
            raise AppError(409, "Facility slug already exists", "duplicate_slug") from exc
    return facility


async def update_facility(
    session: AsyncSession, facility_id: int, payload: FacilityUpdate
) -> Facility:
    async with session.begin():
        facility = await session.scalar(select(Facility).where(Facility.id == facility_id))
        if facility is None:
            raise AppError(404, "Facility not found", "facility_not_found")
        for key, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:  # null means "leave as is", not "clear a NOT NULL column"
                setattr(facility, key, value)
        await session.flush()
    return facility


async def disable_facility(session: AsyncSession, facility_id: int) -> Facility:
    """Soft-disable: old bookings still point at this row."""
    async with session.begin():
        facility = await session.scalar(select(Facility).where(Facility.id == facility_id))
        if facility is None:
            raise AppError(404, "Facility not found", "facility_not_found")
        facility.is_active = False
        await session.flush()
    return facility


async def list_sports(session: AsyncSession, *, include_inactive: bool) -> list[Sport]:
    query = select(Sport)
    if not include_inactive:
        query = query.where(Sport.is_active.is_(True))
    return list((await session.scalars(query.order_by(Sport.id))).all())


async def create_sport(session: AsyncSession, payload: SportCreate) -> Sport:
    sport = Sport(**payload.model_dump())
    async with session.begin():
        session.add(sport)
        try:
            await session.flush()
        except IntegrityError as exc:
            raise AppError(409, "Sport slug already exists", "duplicate_slug") from exc
    return sport


async def update_sport(session: AsyncSession, sport_id: int, payload: SportUpdate) -> Sport:
    async with session.begin():
        sport = await session.scalar(select(Sport).where(Sport.id == sport_id))
        if sport is None:
            raise AppError(404, "Sport not found", "sport_not_found")
        data = payload.model_dump(exclude_unset=True)
        if data.get("name") is not None:
            sport.name = data["name"]
        await session.flush()
    return sport


async def disable_sport(session: AsyncSession, sport_id: int) -> Sport:
    async with session.begin():
        sport = await session.scalar(select(Sport).where(Sport.id == sport_id))
        if sport is None:
            raise AppError(404, "Sport not found", "sport_not_found")
        sport.is_active = False
        await session.flush()
    return sport


async def list_pricing(session: AsyncSession, *, include_inactive: bool) -> list[FacilitySport]:
    query = select(FacilitySport)
    if not include_inactive:
        query = query.where(FacilitySport.is_active.is_(True))
    return list((await session.scalars(query.order_by(FacilitySport.id))).all())


async def create_pricing(session: AsyncSession, payload: PricingCreate) -> FacilitySport:
    async with session.begin():
        facility = await session.scalar(
            select(Facility).where(Facility.id == payload.facility_id)
        )
        sport = await session.scalar(select(Sport).where(Sport.id == payload.sport_id))
        if facility is None or sport is None:
            raise AppError(404, "Facility or sport not found", "facility_or_sport_not_found")

        link = FacilitySport(
            facility_id=payload.facility_id,
            sport_id=payload.sport_id,
            max_parallel=payload.max_parallel,
        )
        session.add(link)
        try:
            await session.flush()
        except IntegrityError as exc:
            raise AppError(409, "Pricing link already exists", "duplicate_pricing_link") from exc
    return link


async def update_pricing(
    session: AsyncSession, link_id: int, payload: PricingUpdate
) -> FacilitySport:
    async with session.begin():
        link = await session.scalar(select(FacilitySport).where(FacilitySport.id == link_id))
        if link is None:
            raise AppError(404, "Pricing link not found", "pricing_not_found")
        if payload.max_parallel is not None:
            link.max_parallel = payload.max_parallel
        await session.flush()
    return link


async def disable_pricing(session: AsyncSession, link_id: int) -> FacilitySport:
    async with session.begin():
        link = await session.scalar(select(FacilitySport).where(FacilitySport.id == link_id))
        if link is None:
            raise AppError(404, "Pricing link not found", "pricing_not_found")
        link.is_active = False
        await session.flush()
    return link


async def public_facilities(session: AsyncSession) -> list[dict[str, Any]]:
    """Active facilities, each with the sports currently offered there."""
    facilities = list(
        (
            await session.scalars(
                select(Facility).where(Facility.is_active.is_(True)).order_by(Facility.id)
            )
        ).all()
    )
    sports = list(
        (await session.scalars(select(Sport).where(Sport.is_active.is_(True)))).all()
    )
    links = list(
        (
            await session.scalars(
                select(FacilitySport).where(FacilitySport.is_active.is_(True))
            )
        ).all()
    )
    sport_by_id = {sport.id: sport for sport in sports}
    by_facility: dict[int, list[dict[str, Any]]] = {}
    for link in links:
        sport = sport_by_id.get(link.sport_id)
        if sport is not None:
            by_facility.setdefault(link.facility_id, []).append(
                {
                    "id": sport.id,
                    "slug": sport.slug,
                    "name": sport.name,
                    "is_active": sport.is_active,
                    "facility_sport_id": link.id,
                }
            )

    result: list[dict[str, Any]] = []
    for facility in facilities:
        result.append(
            {
                "id": facility.id,
                "slug": facility.slug,
                "name": facility.name,
                "kind": facility.kind,
                "open_hours": facility.open_hours,
                "price_per_slot_paise": facility.price_per_slot_paise,
                "is_active": facility.is_active,
                "sports": by_facility.get(facility.id, []),
            }
        )
    return result
