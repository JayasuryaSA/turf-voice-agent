from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.db.models import (
    Booking,
    BookingStatus,
    EscalationRequest,
    EscalationStatus,
    Facility,
    FacilitySport,
    Payment,
    PaymentStatus,
    RefundRequest,
    Slot,
    Sport,
)
from app.main import app
from tests.conftest import (
    TEST_ADMIN_EMAIL,
    TEST_ADMIN_PASSWORD,
    TEST_AGENT_KEY,
    TEST_TELEGRAM_WEBHOOK_SECRET,
)

DAY_START = "2030-01-07T07:00:00+05:30"
OPEN_HOURS = {d: "06:00-09:00" for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
AGENT_HEADERS = {"X-Agent-Key": TEST_AGENT_KEY}
PRICE = 100_000


class FakeBot:
    def __init__(self, token: str) -> None:
        self.token = token
        self.messages: list[dict[str, Any]] = []

    async def send_message(self, chat_id: int, text: str, reply_markup: Any = None) -> Any:
        self.messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return SimpleNamespace(message_id=len(self.messages))


class FakeRefundClient:
    def __init__(self) -> None:
        self.refunds: list[dict[str, Any]] = []

    def refund(self, payment_id: str, data: dict[str, Any]) -> dict[str, Any]:
        self.refunds.append({"payment_id": payment_id, "data": data})
        return {"id": f"rfnd_{len(self.refunds)}", "status": "processed"}


async def cleanup(*, facility_id: int, sport_id: int, link_id: int) -> None:
    async with SessionLocal() as session:
        async with session.begin():
            booking_ids = select(Booking.id).where(Booking.facility_sport_id == link_id)
            await session.execute(
                delete(RefundRequest).where(RefundRequest.booking_id.in_(booking_ids))
            )
            await session.execute(delete(Payment).where(Payment.booking_id.in_(booking_ids)))
            await session.execute(delete(Booking).where(Booking.facility_sport_id == link_id))
            await session.execute(delete(Slot).where(Slot.facility_id == facility_id))
            await session.execute(delete(FacilitySport).where(FacilitySport.id == link_id))
            await session.execute(delete(Sport).where(Sport.id == sport_id))
            await session.execute(delete(Facility).where(Facility.id == facility_id))
    await engine.dispose()


async def mark_booking_confirmed_with_payment(booking_id: str) -> None:
    # Runs while the app is up, in a second event loop. Disposing the app's own pool from here
    # strands its connections, and the app's loop then sometimes hangs when the client exits.
    own = create_async_engine(settings.app_database_url.get_secret_value(), poolclass=NullPool)
    try:
        async with AsyncSession(own) as session:
            async with session.begin():
                booking = await session.get(Booking, booking_id)
                assert booking is not None
                booking.status = BookingStatus.CONFIRMED
                booking.hold_expires_at = None
                session.add(
                    Payment(
                        booking_id=booking.id,
                        razorpay_order_id=f"plink_{uuid4().hex[:8]}",
                        razorpay_payment_id=f"pay_{uuid4().hex[:8]}",
                        amount_paise=booking.amount_paise,
                        status=PaymentStatus.CAPTURED,
                    )
                )
    finally:
        await own.dispose()


async def delete_escalation(escalation_id: str) -> None:
    """Remove the row the escalation test created; it would otherwise pile up in the dev DB."""
    own = create_async_engine(settings.app_database_url.get_secret_value(), poolclass=NullPool)
    try:
        async with AsyncSession(own) as session, session.begin():
            await session.execute(
                delete(EscalationRequest).where(EscalationRequest.id == UUID(escalation_id))
            )
    finally:
        await own.dispose()


async def mark_escalation_open(escalation_id: str) -> None:
    await engine.dispose()
    try:
        async with SessionLocal() as session:
            async with session.begin():
                esc = await session.get(EscalationRequest, escalation_id)
                assert esc is not None
                assert esc.status == EscalationStatus.OPEN
    finally:
        await engine.dispose()


def _admin_headers(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/admin/login", json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_confirmed_booking(
    client: TestClient, auth: dict[str, str]
) -> tuple[int, int, int, str]:
    suffix = uuid4().hex[:8]
    created = client.post(
        "/admin/facilities",
        json={
            "slug": f"tg-ground-{suffix}",
            "name": "TG Ground",
            "kind": "ground",
            "open_hours": OPEN_HOURS,
            "price_per_slot_paise": PRICE,
        },
        headers=auth,
    )
    assert created.status_code == 201, created.text
    facility_id = created.json()["id"]

    created_sport = client.post(
        "/admin/sports",
        json={"slug": f"tg-sport-{suffix}", "name": "TG Sport"},
        headers=auth,
    )
    assert created_sport.status_code == 201, created_sport.text
    sport_id = created_sport.json()["id"]

    created_link = client.post(
        "/admin/pricing",
        json={"facility_id": facility_id, "sport_id": sport_id, "max_parallel": 1},
        headers=auth,
    )
    assert created_link.status_code == 201, created_link.text
    link_id = created_link.json()["id"]

    hold = client.post(
        "/bookings",
        json={
            "facility_sport_id": link_id,
            "start_at": DAY_START,
            "caller_phone": "+919999999999",
            "caller_name": "TG Caller",
        },
        headers={"Idempotency-Key": str(uuid4()), **AGENT_HEADERS},
    )
    assert hold.status_code == 201, hold.text
    booking_id = hold.json()["id"]
    asyncio.run(mark_booking_confirmed_with_payment(booking_id))
    return facility_id, sport_id, link_id, booking_id


def test_telegram_webhook_rejects_bad_secret() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/webhooks/telegram",
            json={"callback_query": {"data": "refund:x:approve"}},
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        )
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_telegram_secret"


def test_refund_approve_and_deny_callbacks(monkeypatch: Any) -> None:
    import app.services.hitl as hitl
    import app.services.telegram as telegram_service

    fake_bot = FakeBot("test")
    fake_refunds = FakeRefundClient()
    monkeypatch.setattr(telegram_service, "Bot", lambda token: fake_bot)
    monkeypatch.setattr(hitl, "_refund_client", lambda _: fake_refunds)

    facility_id = sport_id = link_id = None
    try:
        with TestClient(app) as client:
            auth = _admin_headers(client)
            facility_id, sport_id, link_id, booking_id = _create_confirmed_booking(client, auth)

            cancel = client.post(
                f"/bookings/{booking_id}/cancel-request",
                json={"reason": "Plans changed"},
                headers=AGENT_HEADERS,
            )
            assert cancel.status_code == 201, cancel.text
            refund = cancel.json()
            assert refund["status"] == "pending_admin"
            refund_id = refund["id"]

            # Approve callback.
            cb = client.post(
                "/webhooks/telegram",
                json={"callback_query": {"data": f"refund:{refund_id}:approve"}},
                headers={"X-Telegram-Bot-Api-Secret-Token": TEST_TELEGRAM_WEBHOOK_SECRET},
            )
            assert cb.status_code == 200, cb.text
            assert cb.json()["changed"] is True

            booking = client.get(f"/bookings/{booking_id}", headers=AGENT_HEADERS)
            assert booking.status_code == 200
            assert booking.json()["status"] == "cancelled"

            refunds = client.get("/admin/refunds", headers=auth)
            assert refunds.status_code == 200
            row = next(r for r in refunds.json() if r["id"] == refund_id)
            assert row["status"] == "approved"
            assert len(fake_refunds.refunds) == 1

            # Replay approve callback: idempotent.
            replay = client.post(
                "/webhooks/telegram",
                json={"callback_query": {"data": f"refund:{refund_id}:approve"}},
                headers={"X-Telegram-Bot-Api-Secret-Token": TEST_TELEGRAM_WEBHOOK_SECRET},
            )
            assert replay.status_code == 200
            assert replay.json()["changed"] is False
            assert len(fake_refunds.refunds) == 1

            # Deny on a fresh pending refund.
            hold2 = client.post(
                "/bookings",
                json={
                    "facility_sport_id": link_id,
                    "start_at": "2030-01-07T08:00:00+05:30",
                    "caller_phone": "+919999999999",
                    "caller_name": "TG Caller 2",
                },
                headers={"Idempotency-Key": str(uuid4()), **AGENT_HEADERS},
            )
            assert hold2.status_code == 201, hold2.text
            booking2_id = hold2.json()["id"]
            asyncio.run(mark_booking_confirmed_with_payment(booking2_id))
            cancel2 = client.post(
                f"/bookings/{booking2_id}/cancel-request",
                json={"reason": "Changed mind"},
                headers=AGENT_HEADERS,
            )
            assert cancel2.status_code == 201
            refund2_id = cancel2.json()["id"]

            deny = client.post(
                "/webhooks/telegram",
                json={"callback_query": {"data": f"refund:{refund2_id}:deny"}},
                headers={"X-Telegram-Bot-Api-Secret-Token": TEST_TELEGRAM_WEBHOOK_SECRET},
            )
            assert deny.status_code == 200
            assert deny.json()["changed"] is True

            refunds = client.get("/admin/refunds", headers=auth)
            row2 = next(r for r in refunds.json() if r["id"] == refund2_id)
            assert row2["status"] == "denied"
    finally:
        if facility_id is not None and sport_id is not None and link_id is not None:
            asyncio.run(cleanup(facility_id=facility_id, sport_id=sport_id, link_id=link_id))


def test_escalation_callback_updates_status(
    monkeypatch: Any, request: pytest.FixtureRequest
) -> None:
    import app.services.telegram as telegram_service

    fake_bot = FakeBot("test")
    monkeypatch.setattr(telegram_service, "Bot", lambda token: fake_bot)

    with TestClient(app) as client:
        auth = _admin_headers(client)
        created = client.post(
            "/admin/escalations",
            json={
                "caller_phone": "+919999999999",
                "reason": "Needs human",
                "summary": "Caller asked for help",
                "transcript_snippet": [{"role": "user", "text": "Need a person"}],
            },
            headers=auth,
        )
        assert created.status_code == 201, created.text
        escalation_id = created.json()["id"]
        # Runs at teardown, after the client has shut down, even if an assertion below fails.
        request.addfinalizer(lambda: asyncio.run(delete_escalation(escalation_id)))

        cb = client.post(
            "/webhooks/telegram",
            json={"callback_query": {"data": f"escalation:{escalation_id}:resolved"}},
            headers={"X-Telegram-Bot-Api-Secret-Token": TEST_TELEGRAM_WEBHOOK_SECRET},
        )
        assert cb.status_code == 200, cb.text
        assert cb.json()["changed"] is True

        listed = client.get("/admin/escalations?status=resolved", headers=auth)
        assert listed.status_code == 200
        assert any(e["id"] == escalation_id for e in listed.json())
        # The Telegram send runs after the reply; its message id must still reach the row.
        row = next(e for e in listed.json() if e["id"] == escalation_id)
        assert row["telegram_message_id"] is not None

        # Replay: idempotent.
        replay = client.post(
            "/webhooks/telegram",
            json={"callback_query": {"data": f"escalation:{escalation_id}:resolved"}},
            headers={"X-Telegram-Bot-Api-Secret-Token": TEST_TELEGRAM_WEBHOOK_SECRET},
        )
        assert replay.status_code == 200
        assert replay.json()["changed"] is False
