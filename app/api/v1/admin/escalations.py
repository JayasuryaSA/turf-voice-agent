"""Admin escalation queue."""

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import EscalationRequest, EscalationStatus
from app.schemas.escalation import EscalationCreate, EscalationOut, EscalationUpdate
from app.services import manage
from app.services.hitl import record_telegram_message

log = structlog.get_logger(__name__)
router = APIRouter(
    prefix="/admin/escalations",
    tags=["admin-escalations"],
    dependencies=[Depends(require_admin)],
)


async def _notify_admin(escalation: EscalationRequest) -> None:
    try:
        from app.services.telegram import send_escalation

        sent = await send_escalation(escalation=escalation)
        await record_telegram_message(EscalationRequest, escalation.id, sent.message_id)
    except Exception:
        # The escalation is already recorded; the admin can still see it in the queue.
        log.warning("escalation telegram failed", escalation_id=str(escalation.id), exc_info=True)


@router.post(
    "",
    response_model=EscalationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an escalation (and notify admin on Telegram)",
)
async def create_escalation(
    payload: EscalationCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    background: BackgroundTasks,
) -> EscalationRequest:
    escalation = await manage.create_escalation(
        session,
        caller_phone=payload.caller_phone,
        reason=payload.reason,
        summary=payload.summary,
        transcript_snippet=payload.transcript_snippet,
    )
    # After the reply: the caller is waiting to hear "a human will reach out", not for Telegram.
    background.add_task(_notify_admin, escalation)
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
