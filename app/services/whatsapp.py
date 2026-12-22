"""Send WhatsApp messages via OpenWA (optional, best-effort)."""

from __future__ import annotations

import re

import httpx

from app.core.config import settings


def configured() -> bool:
    return bool(settings.openwa_base_url and settings.openwa_api_key and settings.openwa_session_id)


def _chat_id(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        digits = "91" + digits
    if not digits:
        raise ValueError("phone has no digits")
    return f"{digits}@c.us"


async def send_text(*, phone: str, text: str) -> None:
    if not configured():
        raise RuntimeError("OpenWA is not configured")
    url = (
        f"{settings.openwa_base_url.rstrip('/')}/api/sessions/"
        f"{settings.openwa_session_id}/messages/send-text"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            url,
            headers={"X-API-Key": settings.openwa_api_key},
            json={"chatId": _chat_id(phone), "text": text},
        )
    response.raise_for_status()
