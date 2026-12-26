"""Public catalogue: what can be booked. The voice agent calls these over HTTP."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.schemas.facility import PublicFacilityOut
from app.services import catalog

router = APIRouter(prefix="/facilities", tags=["facilities"])


@router.get("", response_model=list[PublicFacilityOut], summary="List active facilities and sports")
async def list_facilities(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict[str, Any]]:
    return await catalog.public_facilities(session)
