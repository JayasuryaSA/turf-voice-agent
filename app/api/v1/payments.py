"""Agent-facing payment endpoints."""

import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_agent
from app.db.models import Booking
from app.schemas.payment import PaymentLinkCreate, PaymentOut
from app.services import whatsapp
from app.services.payments import create_payment_link
from app.services.telegram import send_payment_link

router = APIRouter(prefix="/payments", tags=["payments"])
log = logging.getLogger(__name__)


class PaymentLinkOut(BaseModel):
    payment: PaymentOut
    short_url: str


async def _deliver(booking: Booking, url: str) -> None:
    text = (
        f"Payment link for your turf booking\n"
        f"Booking: {booking.id}\n"
        f"Amount: INR {booking.amount_paise / 100:.2f}\n"
        f"Pay here: {url}"
    )
    try:
        if whatsapp.configured():
            await whatsapp.send_text(phone=booking.caller_phone, text=text)
        else:
            await send_payment_link(booking=booking, url=url)
    except Exception:
        # Link is already stored; delivery is best-effort.
        log.warning("payment link delivery failed", extra={"booking_id": str(booking.id)})


@router.post(
    "/link",
    response_model=PaymentLinkOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a Razorpay payment link for a held booking",
    dependencies=[Depends(require_agent)],
)
async def create_link(
    payload: PaymentLinkCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    background: BackgroundTasks,
) -> PaymentLinkOut:
    result = await create_payment_link(session, booking_id=payload.booking_id)
    if result.created:
        # After the reply: the caller is on the phone and only needs the link itself.
        background.add_task(_deliver, result.booking, result.short_url)
    payment = PaymentOut.model_validate(result.payment).model_copy(
        update={"short_url": result.short_url}
    )
    return PaymentLinkOut(payment=payment, short_url=result.short_url)
