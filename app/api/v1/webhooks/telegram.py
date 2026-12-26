"""Telegram webhook: admin Approve/Deny and escalation buttons."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.errors import AppError
from app.db.models import EscalationStatus
from app.services.hitl import approve_refund, deny_refund, set_escalation_status
from app.services.telegram import parse_callback, verify_webhook_secret

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/telegram", summary="Telegram bot webhook")
async def telegram_webhook(
    update: dict[str, Any],
    session: Annotated[AsyncSession, Depends(get_session)],
    secret_token: Annotated[str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = None,
) -> dict[str, Any]:
    verify_webhook_secret(secret_token)

    callback = update.get("callback_query")
    if not isinstance(callback, dict):
        return {"ok": True, "ignored": True}

    data = callback.get("data")
    if not isinstance(data, str):
        raise AppError(400, "Missing callback data", "invalid_callback_data")

    kind, entity_id, action = parse_callback(data)
    try:
        target_id = UUID(entity_id)
    except ValueError as exc:
        raise AppError(400, "Invalid callback id", "invalid_callback_data") from exc

    if kind == "refund":
        if action == "approve":
            result = await approve_refund(session, refund_id=target_id)
            return {"ok": True, "kind": kind, "action": action, "changed": result.changed}
        if action == "deny":
            result = await deny_refund(session, refund_id=target_id)
            return {"ok": True, "kind": kind, "action": action, "changed": result.changed}
        raise AppError(400, "Unknown refund action", "invalid_callback_data")

    if kind == "escalation":
        mapping = {
            "resolved": EscalationStatus.RESOLVED,
            "acknowledged": EscalationStatus.ACKNOWLEDGED,
        }
        status = mapping.get(action)
        if status is None:
            raise AppError(400, "Unknown escalation action", "invalid_callback_data")
        _, changed = await set_escalation_status(session, escalation_id=target_id, status=status)
        return {"ok": True, "kind": kind, "action": action, "changed": changed}

    raise AppError(400, "Unknown callback kind", "invalid_callback_data")
