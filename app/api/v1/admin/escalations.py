"""Admin escalation queue."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import EscalationRequest, EscalationStatus
from app.schemas.escalation import EscalationOut, EscalationUpdate
from app.services import manage

router = APIRouter(
    prefix="/admin/escalations",
    tags=["admin-escalations"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[EscalationOut], summary="List escalations")
async def list_escalations(
    session: Annotated[AsyncSession, Depends(get_session)],
    status: EscalationStatus | None = None,
) -> list[EscalationRequest]:
    return await manage.list_escalations(session, status=status)


@router.patch("/{escalation_id}", response_model=EscalationOut, summary="Acknowledge or resolve")
async def update_escalation(
    escalation_id: UUID,
    payload: EscalationUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> EscalationRequest:
    return await manage.resolve_escalation(session, escalation_id, payload.status)
