"""Razorpay payment links and webhook confirmation.

The webhook is the only code path that confirms a booking after money moves.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.db.models import (
    Booking,
    BookingStatus,
    Payment,
    PaymentStatus,
    RefundRequest,
    RefundStatus,
)
from app.services.hitl import RazorpayRefundClient, approve_refund

# capture_payment_and_confirm refuses these: the money arrived but the booking can't be confirmed
# (hold ran out, booking expired or cancelled) or the payment was already refunded.
LATE_PAYMENT_CODES = frozenset(
    {"hold_expired", "booking_not_confirmable", "payment_not_capturable"}
)


class RazorpayLinkClient(Protocol):
    """Small seam so tests can pass a fake client without network calls."""

    def create(self, data: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(slots=True, frozen=True)
class PaymentLinkResult:
    payment: Payment
    short_url: str
    booking: Booking
    created: bool


def _client(client: RazorpayLinkClient | None) -> RazorpayLinkClient:
    if client is not None:
        return client
    import razorpay  # type: ignore[import-untyped]

    link_client: RazorpayLinkClient = razorpay.Client(
        auth=(
            settings.razorpay_key_id.get_secret_value(),
            settings.razorpay_key_secret.get_secret_value(),
        )
    ).payment_link
    return link_client


def verify_webhook_signature(body: bytes, signature: str) -> None:
    expected = hmac.new(
        settings.razorpay_webhook_secret.get_secret_value().encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise AppError(400, "Invalid webhook signature", "invalid_webhook_signature")


async def create_payment_link(
    session: AsyncSession,
    *,
    booking_id: UUID,
    client: RazorpayLinkClient | None = None,
    now: datetime | None = None,
) -> PaymentLinkResult:
    """Create a Razorpay payment link for a held booking and store our Payment row."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None or current.utcoffset() is None:
        raise AppError(400, "now must be timezone-aware", "naive_datetime")

    razorpay = _client(client)

    async with session.begin():
        booking = await session.scalar(
            select(Booking).where(Booking.id == booking_id).with_for_update()
        )
        if booking is None:
            raise AppError(404, "Booking not found", "booking_not_found")
        if booking.status == BookingStatus.CONFIRMED:
            raise AppError(409, "Booking is already confirmed", "booking_already_confirmed")
        if booking.status not in (BookingStatus.HELD, BookingStatus.PENDING_PAYMENT):
            raise AppError(409, "Booking cannot accept payment", "booking_not_payable")
        if booking.hold_expires_at is not None and booking.hold_expires_at <= current:
            raise AppError(409, "Booking hold has expired", "hold_expired")

        existing = await session.scalar(
            select(Payment)
            .where(
                Payment.booking_id == booking.id,
                Payment.status.in_([PaymentStatus.CREATED, PaymentStatus.CAPTURED]),
                Payment.razorpay_order_id.is_not(None),
            )
            .order_by(Payment.created_at.desc())
            .with_for_update()
        )
        if existing is not None:
            short_url = _short_url(existing.webhook_payload)
            if existing.status == PaymentStatus.CAPTURED:
                return PaymentLinkResult(
                    payment=existing, short_url=short_url or "", booking=booking, created=False
                )
            if short_url:
                return PaymentLinkResult(
                    payment=existing, short_url=short_url, booking=booking, created=False
                )
            # Link exists but we didn't persist the URL (shouldn't happen); recreate is
            # safer than guessing. Fall through to create a fresh link.

        # Mint our payment id first so the Razorpay note points back to this row.
        payment = Payment(
            booking_id=booking.id,
            amount_paise=booking.amount_paise,
            status=PaymentStatus.CREATED,
        )
        session.add(payment)
        await session.flush()

        # The SDK does blocking HTTP; a worker thread keeps the event loop free for other calls.
        link = await asyncio.to_thread(
            razorpay.create,
            {
                "amount": booking.amount_paise,
                "currency": "INR",
                "accept_partial": False,
                "reference_id": str(booking.id),
                "description": f"Turf booking {booking.id}",
                "customer": {"name": booking.caller_name, "contact": booking.caller_phone},
                "notify": {"sms": False, "email": False},
                "notes": {"booking_id": str(booking.id), "payment_id": str(payment.id)},
            },
        )
        link_id = _str_field(link, "id")
        short_url = _str_field(link, "short_url")
        if not link_id or not short_url:
            raise AppError(502, "Razorpay did not return a payment link", "razorpay_bad_response")

        payment.razorpay_order_id = link_id
        payment.webhook_payload = {"short_url": short_url}
        booking.status = BookingStatus.PENDING_PAYMENT
        await session.flush()
        return PaymentLinkResult(
            payment=payment, short_url=short_url, booking=booking, created=True
        )


def _short_url(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get("short_url")
    return value if isinstance(value, str) and value else None


def _str_field(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def _entity(payload: dict[str, Any], *path: str) -> dict[str, Any] | None:
    current: Any = payload
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current if isinstance(current, dict) else None


def parse_webhook(payload: dict[str, Any]) -> tuple[str, str, int, dict[str, Any]]:
    """Return (link_id, payment_id, amount_paise, raw_payload) for supported events."""
    event = payload.get("event")
    if event not in {"payment_link.paid", "payment.captured"}:
        raise AppError(400, f"Unsupported webhook event: {event!r}", "unsupported_webhook_event")

    payment = _entity(payload, "payload", "payment", "entity") or {}
    link = _entity(payload, "payload", "payment_link", "entity") or {}

    payment_id = _str_field(payment, "id")
    amount = payment.get("amount")
    link_id = _str_field(link, "id") or _str_field(payment, "payment_link_id")
    if not payment_id or not isinstance(amount, int):
        raise AppError(400, "Webhook payload missing payment fields", "invalid_webhook_payload")

    if not link_id:
        notes = payment.get("notes")
        note_payment_id = notes.get("payment_id") if isinstance(notes, dict) else None
        if isinstance(note_payment_id, str) and note_payment_id:
            # Resolved later by internal payment id.
            link_id = f"note:{note_payment_id}"
        else:
            raise AppError(
                400, "Webhook payload missing payment link id", "invalid_webhook_payload"
            )

    return link_id, payment_id, amount, payload


async def capture_payment_and_confirm(
    session: AsyncSession,
    *,
    link_id: str,
    razorpay_payment_id: str,
    amount_paise: int,
    webhook_payload: dict[str, Any],
    now: datetime | None = None,
) -> Booking:
    """Record a captured Razorpay payment and confirm its booking in one transaction."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None or current.utcoffset() is None:
        raise AppError(400, "now must be timezone-aware", "naive_datetime")

    async with session.begin():
        payment = await _find_payment_for_webhook(
            session, link_id=link_id, razorpay_payment_id=razorpay_payment_id
        )
        if payment is None:
            raise AppError(404, "Payment not found for webhook", "payment_not_found")

        if payment.status == PaymentStatus.CAPTURED:
            if payment.razorpay_payment_id == razorpay_payment_id:
                booking = await session.scalar(
                    select(Booking).where(Booking.id == payment.booking_id).with_for_update()
                )
                if booking is None:
                    raise AppError(404, "Booking not found", "booking_not_found")
                if booking.status == BookingStatus.CONFIRMED:
                    return booking
                # Captured payment but booking not confirmed yet; fall through to confirm.
            else:
                raise AppError(409, "Payment already captured", "payment_already_captured")
        elif payment.status not in (PaymentStatus.CREATED, PaymentStatus.FAILED):
            raise AppError(409, "Payment cannot be captured", "payment_not_capturable")

        if amount_paise != payment.amount_paise:
            raise AppError(409, "Payment amount does not match booking", "amount_mismatch")

        booking = await session.scalar(
            select(Booking).where(Booking.id == payment.booking_id).with_for_update()
        )
        if booking is None:
            raise AppError(404, "Booking not found", "booking_not_found")
        if booking.status == BookingStatus.CONFIRMED:
            # Keep the payment record consistent even if booking was confirmed earlier.
            payment.status = PaymentStatus.CAPTURED
            payment.razorpay_payment_id = razorpay_payment_id
            payment.webhook_payload = webhook_payload
            await session.flush()
            return booking
        if booking.hold_expires_at is not None and booking.hold_expires_at <= current:
            raise AppError(409, "Booking hold has expired", "hold_expired")
        if booking.status not in (BookingStatus.HELD, BookingStatus.PENDING_PAYMENT):
            raise AppError(409, "Booking can no longer be confirmed", "booking_not_confirmable")

        payment.status = PaymentStatus.CAPTURED
        payment.razorpay_payment_id = razorpay_payment_id
        payment.webhook_payload = webhook_payload
        booking.status = BookingStatus.CONFIRMED
        booking.hold_expires_at = None
        await session.flush()
        return booking


async def refund_late_payment(
    session: AsyncSession,
    *,
    link_id: str,
    razorpay_payment_id: str,
    amount_paise: int,
    webhook_payload: dict[str, Any],
    refund_client: RazorpayRefundClient | None = None,
) -> tuple[Booking, bool]:
    """Refund in full a payment that arrived for a booking that can no longer be confirmed.

    The payment and a refund request are committed first and only then is Razorpay asked to
    refund. If that call fails the request stays pending: nothing is lost, and the webhook retry
    finishes the job. Returns (booking, refunded_now); False when it was refunded earlier.
    """
    async with session.begin():
        payment = await _find_payment_for_webhook(
            session, link_id=link_id, razorpay_payment_id=razorpay_payment_id
        )
        if payment is None:
            raise AppError(404, "Payment not found for webhook", "payment_not_found")
        booking = await session.scalar(
            select(Booking).where(Booking.id == payment.booking_id).with_for_update()
        )
        if booking is None:
            raise AppError(404, "Booking not found", "booking_not_found")
        if payment.status == PaymentStatus.REFUNDED:
            return booking, False
        if amount_paise != payment.amount_paise:
            raise AppError(409, "Payment amount does not match booking", "amount_mismatch")

        payment.status = PaymentStatus.CAPTURED
        payment.razorpay_payment_id = razorpay_payment_id
        payment.webhook_payload = webhook_payload
        refund = await session.scalar(
            select(RefundRequest).where(
                RefundRequest.booking_id == booking.id,
                RefundRequest.status != RefundStatus.DENIED,
            )
        )
        if refund is None:
            refund = RefundRequest(
                booking_id=booking.id, reason="Payment arrived after the booking hold expired"
            )
            session.add(refund)
        await session.flush()
        refund_id = refund.id

    result = await approve_refund(session, refund_id=refund_id, refund_client=refund_client)
    return result.booking, result.changed


async def _find_payment_for_webhook(
    session: AsyncSession, *, link_id: str, razorpay_payment_id: str
) -> Payment | None:
    by_payment = await session.scalar(
        select(Payment).where(Payment.razorpay_payment_id == razorpay_payment_id).with_for_update()
    )
    if by_payment is not None:
        return by_payment

    if link_id.startswith("note:"):
        raw = link_id.removeprefix("note:")
        try:
            payment_uuid = UUID(raw)
        except ValueError:
            return None
        return await session.scalar(
            select(Payment).where(Payment.id == payment_uuid).with_for_update()
        )

    return await session.scalar(
        select(Payment).where(Payment.razorpay_order_id == link_id).with_for_update()
    )
