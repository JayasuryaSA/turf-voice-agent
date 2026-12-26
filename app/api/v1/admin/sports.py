"""Admin sports catalogue. Rows are soft-disabled, never deleted."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import Sport
from app.schemas.sport import SportCreate, SportOut, SportUpdate
from app.services import catalog

router = APIRouter(
    prefix="/admin/sports",
    tags=["admin-sports"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[SportOut], summary="List sports")
async def list_sports(
    session: Annotated[AsyncSession, Depends(get_session)],
    include_inactive: bool = False,
) -> list[Sport]:
    return await catalog.list_sports(session, include_inactive=include_inactive)


@router.post(
    "", response_model=SportOut, status_code=status.HTTP_201_CREATED, summary="Create sport"
)
async def create_sport(
    payload: SportCreate, session: Annotated[AsyncSession, Depends(get_session)]
) -> Sport:
    return await catalog.create_sport(session, payload)


@router.patch("/{sport_id}", response_model=SportOut, summary="Update sport")
async def update_sport(
    sport_id: int, payload: SportUpdate, session: Annotated[AsyncSession, Depends(get_session)]
) -> Sport:
    return await catalog.update_sport(session, sport_id, payload)


@router.post("/{sport_id}/disable", response_model=SportOut, summary="Soft-disable sport")
async def disable_sport(
    sport_id: int, session: Annotated[AsyncSession, Depends(get_session)]
) -> Sport:
    return await catalog.disable_sport(session, sport_id)
