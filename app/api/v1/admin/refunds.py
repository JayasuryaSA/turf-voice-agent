"""Admin refund queue. Approving/denying happens via Telegram on Day 7."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.db.models import RefundRequest
from app.schemas.refund import RefundOut
from app.services import manage

router = APIRouter(
    prefix="/admin/refunds",
    tags=["admin-refunds"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[RefundOut], summary="List refund requests")
async def list_refunds(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[RefundRequest]:
    return await manage.list_refunds(session)
