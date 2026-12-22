"""Admin escalation queue."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import EscalationRequest, EscalationStatus
from app.schemas.escalation import EscalationCreate, EscalationOut, EscalationUpdate
from app.services import manage

router = APIRouter(
    prefix="/admin/escalations",
    tags=["admin-escalations"],
    dependencies=[Depends(require_admin)],
)


@router.post(
    "",
    response_model=EscalationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an escalation (and notify admin on Telegram)",
)
async def create_escalation(
    payload: EscalationCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> EscalationRequest:
    escalation = await manage.create_escalation(
        session,
        caller_phone=payload.caller_phone,
        reason=payload.reason,
        summary=payload.summary,
        transcript_snippet=payload.transcript_snippet,
    )
    try:
        from app.services.telegram import send_escalation

        sent = await send_escalation(escalation=escalation)
        async with session.begin():
            escalation.telegram_message_id = sent.message_id
            session.add(escalation)
    except Exception:
        # Escalation stays recorded even if Telegram is down.
        pass
    return escalation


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
