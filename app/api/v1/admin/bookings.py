"""Admin booking view. No state changes happen here."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import Booking
from app.schemas.booking import BookingOut
from app.services import manage

router = APIRouter(
    prefix="/admin/bookings",
    tags=["admin-bookings"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[BookingOut], summary="List bookings")
async def list_bookings(
    session: Annotated[AsyncSession, Depends(get_session)],
    on_date: Annotated[date | None, Query(alias="date")] = None,
    facility_id: int | None = None,
    sport_slug: str | None = None,
) -> list[Booking]:
    return await manage.list_bookings(
        session, on_date=on_date, facility_id=facility_id, sport_slug=sport_slug
    )
