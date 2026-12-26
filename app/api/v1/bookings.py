"""Agent-facing booking endpoints: the HTTP surface the voice worker calls.

All routes require the `X-Agent-Key` header. The catalogue and availability
routers stay open — they expose only read-only, non-personal data.
"""

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_agent
from app.db.models import Booking, RefundRequest
from app.schemas.booking import BookingOut, CancelRequest, HoldRequest
from app.schemas.refund import RefundOut
from app.services import manage
from app.services.bookings import hold_slot
from app.services.hitl import record_telegram_message
from app.services.manage import get_booking, request_cancellation

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/bookings", tags=["bookings"])


async def _notify_admin(refund: RefundRequest, booking: Booking) -> None:
    try:
        from app.services.telegram import send_refund_approval

        sent = await send_refund_approval(refund_request=refund, booking=booking)
        await record_telegram_message(RefundRequest, refund.id, sent.message_id)
    except Exception:
        # The refund request is already saved; it stays pending in the admin queue.
        log.warning("refund telegram failed", refund_id=str(refund.id), exc_info=True)


@router.post(
    "",
    response_model=BookingOut,
    status_code=status.HTTP_201_CREATED,
    summary="Hold a slot",
    dependencies=[Depends(require_agent)],
)
async def create_hold(
    payload: HoldRequest,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=1, max_length=255)
    ],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Booking:
    """The caller (browser or voice tool) generates one UUID v4 per attempt and
    sends it in the `Idempotency-Key` header. A retry with the same key gets the
    original booking back instead of consuming a second seat."""
    return await hold_slot(
        session,
        facility_sport_id=payload.facility_sport_id,
        start_at=payload.start_at,
        caller_phone=payload.caller_phone,
        caller_name=payload.caller_name,
        idempotency_key=idempotency_key,
    )


@router.get(
    "/lookup",
    response_model=list[BookingOut],
    summary="List bookings by caller phone",
    dependencies=[Depends(require_agent)],
)
async def bookings_by_phone(
    phone: Annotated[str, Query(min_length=1, max_length=20)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[Booking]:
    return await manage.list_bookings_for_phone(session, phone=phone)


@router.get(
    "/{booking_id}",
    response_model=BookingOut,
    summary="Get booking status",
    dependencies=[Depends(require_agent)],
)
async def booking_status(
    booking_id: UUID, session: Annotated[AsyncSession, Depends(get_session)]
) -> Booking:
    return await get_booking(session, booking_id)


@router.post(
    "/{booking_id}/cancel-request",
    response_model=RefundOut,
    status_code=status.HTTP_201_CREATED,
    summary="Request cancellation (no money moves)",
    dependencies=[Depends(require_agent)],
)
async def cancel_request(
    booking_id: UUID,
    payload: CancelRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    background: BackgroundTasks,
) -> RefundRequest:
    refund, booking, created = await request_cancellation(
        session, booking_id=booking_id, reason=payload.reason
    )
    if created:
        # After the reply: the caller only needs to hear the request went through.
        background.add_task(_notify_admin, refund, booking)
    return refund
