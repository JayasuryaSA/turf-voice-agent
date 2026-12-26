"""Agent-facing escalation endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_agent
from app.db.models import EscalationRequest
from app.schemas.escalation import EscalationCreate, EscalationOut
from app.services import manage

router = APIRouter(prefix="/escalations", tags=["escalations"])


@router.post(
    "",
    response_model=EscalationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an escalation (notifies admin on Telegram)",
    dependencies=[Depends(require_agent)],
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
