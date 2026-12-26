"""Admin facility-sport links: which sport is playable where, and how many in parallel."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import FacilitySport
from app.schemas.facility_sport import PricingCreate, PricingOut, PricingUpdate
from app.services import catalog

router = APIRouter(
    prefix="/admin/pricing",
    tags=["admin-pricing"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[PricingOut], summary="List pricing links")
async def list_pricing(
    session: Annotated[AsyncSession, Depends(get_session)],
    include_inactive: bool = False,
) -> list[FacilitySport]:
    return await catalog.list_pricing(session, include_inactive=include_inactive)


@router.post(
    "",
    response_model=PricingOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create pricing link",
)
async def create_pricing(
    payload: PricingCreate, session: Annotated[AsyncSession, Depends(get_session)]
) -> FacilitySport:
    return await catalog.create_pricing(session, payload)


@router.patch("/{link_id}", response_model=PricingOut, summary="Update capacity")
async def update_pricing(
    link_id: int, payload: PricingUpdate, session: Annotated[AsyncSession, Depends(get_session)]
) -> FacilitySport:
    return await catalog.update_pricing(session, link_id, payload)


@router.post("/{link_id}/disable", response_model=PricingOut, summary="Soft-disable pricing link")
async def disable_pricing(
    link_id: int, session: Annotated[AsyncSession, Depends(get_session)]
) -> FacilitySport:
    return await catalog.disable_pricing(session, link_id)
