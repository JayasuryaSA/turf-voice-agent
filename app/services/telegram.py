"""Telegram notifications for payment links and human-in-the-loop approvals.

Uses python-telegram-bot's Bot for sending; webhook payloads are verified by us.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

from app.core.config import settings
from app.core.errors import AppError
from app.db.models import Booking, EscalationRequest, RefundRequest
from app.services.slots import format_slot


@dataclass(slots=True, frozen=True)
class SentMessage:
    message_id: int


class _NoopBot:
    async def send_message(self, chat_id: int, text: str, reply_markup: Any = None) -> Any:
        return SimpleNamespace(message_id=0)


def _bot(bot: Bot | None = None) -> Bot | _NoopBot:
    if bot is not None:
        return bot
    token = settings.telegram_bot_token.get_secret_value()
    # Avoid real Telegram calls when running with the test default token.
    if token == "123456:test-telegram-token":
        return _NoopBot()
    return Bot(token=token)


def verify_webhook_secret(secret_token: str | None) -> None:
    expected = settings.telegram_webhook_secret.get_secret_value()
    if not secret_token or not hmac.compare_digest(expected, secret_token):
        raise AppError(401, "Invalid Telegram webhook secret", "invalid_telegram_secret")


async def send_payment_link(
    *, booking: Booking, url: str, chat_id: int | None = None, bot: Bot | None = None
) -> SentMessage:
    target = settings.telegram_admin_chat_id if chat_id is None else chat_id
    text = (
        "Payment link for your turf booking\n"
        f"Booking: {booking.id}\n"
        f"Amount: INR {booking.amount_paise / 100:.2f}\n"
        f"Pay here: {url}"
    )
    message = await _bot(bot).send_message(chat_id=target, text=text)
    return SentMessage(message_id=message.message_id)


async def send_booking_confirmed(
    *, booking: Booking, chat_id: int | None = None, bot: Bot | None = None
) -> SentMessage:
    target = settings.telegram_admin_chat_id if chat_id is None else chat_id
    text = (
        "Booking confirmed ✅\n"
        f"Booking: {booking.id}\n"
        f"Slot: {format_slot(booking.slot_start_at)}\n"
        f"Amount: INR {booking.amount_paise / 100:.2f}"
    )
    message = await _bot(bot).send_message(chat_id=target, text=text)
    return SentMessage(message_id=message.message_id)


async def send_late_payment_refunded(
    *, booking: Booking, chat_id: int | None = None, bot: Bot | None = None
) -> SentMessage:
    target = settings.telegram_admin_chat_id if chat_id is None else chat_id
    text = (
        "Late payment refunded\n"
        f"Booking: {booking.id}\n"
        f"Caller: {booking.caller_name} ({booking.caller_phone})\n"
        f"Amount: INR {booking.amount_paise / 100:.2f}\n"
        "The payment arrived after the hold expired, so it was refunded in full."
    )
    message = await _bot(bot).send_message(chat_id=target, text=text)
    return SentMessage(message_id=message.message_id)


async def send_refund_approval(
    *,
    admin_chat_id: int | None = None,
    refund_request: RefundRequest,
    booking: Booking,
    bot: Bot | None = None,
) -> SentMessage:
    chat_id = settings.telegram_admin_chat_id if admin_chat_id is None else admin_chat_id
    text = (
        "Refund approval requested\n"
        f"Refund: {refund_request.id}\n"
        f"Booking: {booking.id}\n"
        f"Caller: {booking.caller_name} ({booking.caller_phone})\n"
        f"Amount: INR {booking.amount_paise / 100:.2f}\n"
        f"Reason: {refund_request.reason}"
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Approve", callback_data=f"refund:{refund_request.id}:approve"
                ),
                InlineKeyboardButton("Deny", callback_data=f"refund:{refund_request.id}:deny"),
            ]
        ]
    )
    message = await _bot(bot).send_message(chat_id=chat_id, text=text, reply_markup=keyboard)
    return SentMessage(message_id=message.message_id)


async def send_escalation(
    *,
    admin_chat_id: int | None = None,
    escalation: EscalationRequest,
    bot: Bot | None = None,
) -> SentMessage:
    chat_id = settings.telegram_admin_chat_id if admin_chat_id is None else admin_chat_id
    snippet = _format_snippet(escalation.transcript_snippet)
    text = (
        "Human escalation requested\n"
        f"Escalation: {escalation.id}\n"
        f"Caller: {escalation.caller_phone or 'unknown'}\n"
        f"Reason: {escalation.reason}\n"
        f"Summary: {escalation.summary}\n"
        f"Transcript: {snippet}"
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Reached out", callback_data=f"escalation:{escalation.id}:resolved"
                ),
                InlineKeyboardButton(
                    "Call later", callback_data=f"escalation:{escalation.id}:acknowledged"
                ),
            ]
        ]
    )
    message = await _bot(bot).send_message(chat_id=chat_id, text=text, reply_markup=keyboard)
    return SentMessage(message_id=message.message_id)


def _format_snippet(snippet: list[dict[str, Any]]) -> str:
    if not snippet:
        return "(none)"
    parts: list[str] = []
    for item in snippet[-3:]:
        role = str(item.get("role", "?"))
        text = str(item.get("text", ""))
        parts.append(f"{role}: {text}")
    return " | ".join(parts)


def parse_callback(data: str) -> tuple[str, str, str]:
    # format: "<kind>:<uuid>:<action>"
    try:
        kind, entity_id, action = data.split(":", 2)
    except ValueError as exc:
        raise AppError(400, "Invalid callback data", "invalid_callback_data") from exc
    if kind not in {"refund", "escalation"} or not entity_id or not action:
        raise AppError(400, "Invalid callback data", "invalid_callback_data")
    return kind, entity_id, action
