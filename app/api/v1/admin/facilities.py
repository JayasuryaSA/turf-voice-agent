"""Admin facility catalogue. Rows are soft-disabled, never deleted."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import Facility
from app.schemas.facility import FacilityCreate, FacilityOut, FacilityUpdate
from app.services import catalog

router = APIRouter(
    prefix="/admin/facilities",
    tags=["admin-facilities"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[FacilityOut], summary="List facilities")
async def list_facilities(
    session: Annotated[AsyncSession, Depends(get_session)],
    include_inactive: bool = False,
) -> list[Facility]:
    return await catalog.list_facilities(session, include_inactive=include_inactive)


@router.post(
    "", response_model=FacilityOut, status_code=status.HTTP_201_CREATED, summary="Create facility"
)
async def create_facility(
    payload: FacilityCreate, session: Annotated[AsyncSession, Depends(get_session)]
) -> Facility:
    return await catalog.create_facility(session, payload)


@router.patch("/{facility_id}", response_model=FacilityOut, summary="Update facility")
async def update_facility(
    facility_id: int,
    payload: FacilityUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Facility:
    return await catalog.update_facility(session, facility_id, payload)


@router.post("/{facility_id}/disable", response_model=FacilityOut, summary="Soft-disable facility")
async def disable_facility(
    facility_id: int, session: Annotated[AsyncSession, Depends(get_session)]
) -> Facility:
    return await catalog.disable_facility(session, facility_id)
