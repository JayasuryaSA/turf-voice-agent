"""Public availability: 1-hour windows with remaining capacity."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.schemas.slots import SlotOfferOut
from app.services.slots import SlotOffer, list_available

router = APIRouter(prefix="/slots", tags=["slots"])


@router.get("", response_model=list[SlotOfferOut], summary="Check availability for one day")
async def availability(
    session: Annotated[AsyncSession, Depends(get_session)],
    facility_id: Annotated[int, Query(gt=0, examples=[1])],
    sport: Annotated[str, Query(min_length=1, examples=["football"])],
    date: Annotated[date, Query(examples=["2030-01-07"])],
) -> list[SlotOffer]:
    return await list_available(
        session, facility_id=facility_id, sport_slug=sport, day=date
    )
