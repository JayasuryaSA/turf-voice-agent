"""Razorpay webhook: the only place a captured payment confirms a booking."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.errors import AppError
from app.db.models import Booking
from app.services import whatsapp
from app.services.payments import (
    LATE_PAYMENT_CODES,
    capture_payment_and_confirm,
    parse_webhook,
    refund_late_payment,
    verify_webhook_signature,
)
from app.services.slots import format_slot
from app.services.telegram import send_booking_confirmed, send_late_payment_refunded

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
log = logging.getLogger(__name__)


async def _tell_caller_refunded(booking: Booking) -> None:
    try:
        if whatsapp.configured():
            await whatsapp.send_text(
                phone=booking.caller_phone,
                text=(
                    "Sorry, your payment reached us after your slot hold expired, so the booking "
                    f"could not be confirmed. We have refunded INR {booking.amount_paise / 100:.2f}"
                    " in full; it can take a few working days to show in your account. "
                    "Please call again to book a new slot."
                ),
            )
        else:
            await send_late_payment_refunded(booking=booking)
    except Exception:
        # The refund is already done; the notice is best-effort.
        log.warning("late payment refund notice failed", extra={"booking_id": str(booking.id)})


@router.post("/razorpay", summary="Razorpay payment webhook")
async def razorpay_webhook(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    signature: Annotated[str | None, Header(alias="X-Razorpay-Signature")] = None,
) -> dict[str, Any]:
    # Read raw bytes before parsing: HMAC is verified over the exact body.
    body = await request.body()
    verify_webhook_signature(body, signature or "")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AppError(400, "Webhook body must be valid JSON", "invalid_webhook_payload") from exc
    if not isinstance(payload, dict):
        raise AppError(400, "Webhook body must be a JSON object", "invalid_webhook_payload")

    link_id, razorpay_payment_id, amount_paise, raw = parse_webhook(payload)
    try:
        booking = await capture_payment_and_confirm(
            session,
            link_id=link_id,
            razorpay_payment_id=razorpay_payment_id,
            amount_paise=amount_paise,
            webhook_payload=raw,
        )
    except AppError as exc:
        if exc.code not in LATE_PAYMENT_CODES:
            raise
        # The money arrived but the booking can't be honoured: give it back.
        booking, refunded_now = await refund_late_payment(
            session,
            link_id=link_id,
            razorpay_payment_id=razorpay_payment_id,
            amount_paise=amount_paise,
            webhook_payload=raw,
        )
        if refunded_now:  # webhook replays must not message the caller again
            await _tell_caller_refunded(booking)
        return {"ok": True, "booking_id": str(booking.id), "status": "refunded"}
    try:
        if whatsapp.configured():
            await whatsapp.send_text(
                phone=booking.caller_phone,
                text=(
                    "Booking confirmed ✅\n"
                    f"Booking: {booking.id}\n"
                    f"Slot: {format_slot(booking.slot_start_at)}\n"
                    f"Amount: INR {booking.amount_paise / 100:.2f}"
                ),
            )
        else:
            await send_booking_confirmed(booking=booking)
    except Exception:
        # Payment + booking confirmation are already durable; notification is best-effort.
        log.warning("booking confirmation delivery failed", extra={"booking_id": str(booking.id)})
    return {"ok": True, "booking_id": str(booking.id), "status": booking.status.value}
