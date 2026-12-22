"""Razorpay webhook: the only place a captured payment confirms a booking."""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.errors import AppError
from app.services.payments import (
    capture_payment_and_confirm,
    parse_webhook,
    verify_webhook_signature,
)
from app.services.telegram import send_booking_confirmed

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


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
    booking = await capture_payment_and_confirm(
        session,
        link_id=link_id,
        razorpay_payment_id=razorpay_payment_id,
        amount_paise=amount_paise,
        webhook_payload=raw,
    )
    try:
        await send_booking_confirmed(booking=booking)
    except Exception:
        # Payment + booking confirmation are already durable; notification is best-effort.
        pass
    return {"ok": True, "booking_id": str(booking.id), "status": booking.status.value}
