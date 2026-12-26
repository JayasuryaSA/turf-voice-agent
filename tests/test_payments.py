"""Payment link + webhook tests (real Postgres for booking state)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.db.models import (
    Booking,
    Facility,
    FacilitySport,
    Payment,
    PaymentStatus,
    RefundRequest,
    RefundStatus,
    Slot,
    Sport,
)
from app.main import app
from tests.conftest import TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD, TEST_AGENT_KEY

DAY = "2030-01-07"
START = "2030-01-07T07:00:00+05:30"
OPEN_HOURS = {d: "06:00-09:00" for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
AGENT_HEADERS = {"X-Agent-Key": TEST_AGENT_KEY}
PRICE = 100_000


class FakeLinkClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.counter = 0
        self.blocked_event_loop: list[bool] = []

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        try:
            asyncio.get_running_loop()
            self.blocked_event_loop.append(True)  # called straight from async code
        except RuntimeError:
            self.blocked_event_loop.append(False)  # called from a worker thread
        self.counter += 1
        self.calls.append(data)
        return {
            "id": f"plink_test_{self.counter}_{uuid4().hex[:6]}",
            "short_url": f"https://rzp.io/i/test{self.counter}",
            "status": "created",
        }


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


def _sign(body: bytes) -> str:
    secret = settings.razorpay_webhook_secret.get_secret_value().encode("utf-8")
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


def _webhook(
    *, link_id: str, payment_id: str, amount: int, event: str = "payment_link.paid"
) -> bytes:
    payload = {
        "event": event,
        "payload": {
            "payment_link": {"entity": {"id": link_id}},
            "payment": {
                "entity": {
                    "id": payment_id,
                    "amount": amount,
                    "status": "captured",
                    "payment_link_id": link_id,
                }
            },
        },
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def test_payment_link_create_and_webhook_confirm(monkeypatch: Any) -> None:
    suffix = uuid4().hex[:8]
    facility_id = sport_id = link_id = None
    fake = FakeLinkClient()
    try:
        with TestClient(app) as client:
            login = client.post(
                "/admin/login",
                json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
            )
            assert login.status_code == 200, login.text
            auth = {"Authorization": f"Bearer {login.json()['access_token']}"}

            created = client.post(
                "/admin/facilities",
                json={
                    "slug": f"pay-ground-{suffix}",
                    "name": "Pay Ground",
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
                json={"slug": f"pay-sport-{suffix}", "name": "Pay Sport"},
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
                    "start_at": START,
                    "caller_phone": "+919999999999",
                    "caller_name": "Pay Caller",
                },
                headers={"Idempotency-Key": str(uuid4()), **AGENT_HEADERS},
            )
            assert hold.status_code == 201, hold.text
            booking_id = hold.json()["id"]

            import app.services.payments as payments_service

            monkeypatch.setattr(payments_service, "_client", lambda _: fake)
            created = client.post(
                "/payments/link", json={"booking_id": booking_id}, headers=AGENT_HEADERS
            )

            assert created.status_code == 201, created.text
            assert fake.blocked_event_loop == [False]  # a slow Razorpay call must not stall the API
            body = created.json()
            assert body["short_url"].startswith("https://rzp.io/i/")
            assert body["payment"]["status"] == "created"
            rzp_link_id = body["payment"]["razorpay_order_id"]
            assert rzp_link_id.startswith("plink_")

            # Bad signature -> 400, no DB write.
            event = _webhook(link_id=rzp_link_id, payment_id="pay_test_1", amount=PRICE)
            bad = client.post(
                "/webhooks/razorpay",
                content=event,
                headers={"Content-Type": "application/json", "X-Razorpay-Signature": "bad"},
            )
            assert bad.status_code == 400
            assert bad.json()["code"] == "invalid_webhook_signature"
            still_pending = client.get(f"/bookings/{booking_id}", headers=AGENT_HEADERS)
            assert still_pending.json()["status"] == "pending_payment"

            # Webhook confirms booking.
            confirmed = client.post(
                "/webhooks/razorpay",
                content=event,
                headers={"Content-Type": "application/json", "X-Razorpay-Signature": _sign(event)},
            )
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["status"] == "confirmed"

            status = client.get(f"/bookings/{booking_id}", headers=AGENT_HEADERS)
            assert status.status_code == 200
            assert status.json()["status"] == "confirmed"
            assert status.json()["hold_expires_at"] is None

            # Replay same event: idempotent.
            replay = client.post(
                "/webhooks/razorpay",
                content=event,
                headers={"Content-Type": "application/json", "X-Razorpay-Signature": _sign(event)},
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["status"] == "confirmed"
    finally:
        if facility_id is not None and sport_id is not None and link_id is not None:
            asyncio.run(cleanup(facility_id=facility_id, sport_id=sport_id, link_id=link_id))


class FakeRefundClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.refunds: list[dict[str, Any]] = []
        self.blocked_event_loop: list[bool] = []

    def refund(self, payment_id: str, data: dict[str, Any]) -> dict[str, Any]:
        try:
            asyncio.get_running_loop()
            self.blocked_event_loop.append(True)  # called straight from async code
        except RuntimeError:
            self.blocked_event_loop.append(False)  # called from a worker thread
        if self.fail:
            raise RuntimeError("razorpay is down")
        self.refunds.append({"payment_id": payment_id, "data": data})
        return {"id": f"rfnd_{len(self.refunds)}", "status": "processed"}


def _hold_has_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on the payments service sees the clock an hour ahead (the 10 min hold is over)."""
    import app.services.payments as payments_service

    real = datetime

    class Later(real):  # type: ignore[valid-type, misc]
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # noqa: ANN401
            return real.now(tz) + timedelta(hours=1)

    monkeypatch.setattr(payments_service, "datetime", Later)


async def _db_state(booking_id: str) -> tuple[str, str, list[str]]:
    """Read through a private connection so the running app's pool is never touched."""
    own = create_async_engine(settings.app_database_url.get_secret_value(), poolclass=NullPool)
    try:
        async with AsyncSession(own) as session:
            booking = await session.get(Booking, booking_id)
            assert booking is not None
            payment = await session.scalar(select(Payment).where(Payment.booking_id == booking.id))
            assert payment is not None
            refunds = await session.scalars(
                select(RefundRequest.status).where(RefundRequest.booking_id == booking.id)
            )
            return booking.status.value, payment.status.value, [s.value for s in refunds]
    finally:
        await own.dispose()


def _late_payment_setup(client: TestClient, ids: dict[str, Any]) -> str:
    """A booking with a live payment link; the caller then makes the hold expire."""
    suffix = uuid4().hex[:8]
    login = client.post(
        "/admin/login", json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD}
    )
    auth = {"Authorization": f"Bearer {login.json()['access_token']}"}
    facility = client.post(
        "/admin/facilities",
        json={
            "slug": f"late-ground-{suffix}",
            "name": "Late Ground",
            "kind": "ground",
            "open_hours": OPEN_HOURS,
            "price_per_slot_paise": PRICE,
        },
        headers=auth,
    )
    ids["facility_id"] = facility.json()["id"]
    sport = client.post(
        "/admin/sports", json={"slug": f"late-sport-{suffix}", "name": "Late Sport"}, headers=auth
    )
    ids["sport_id"] = sport.json()["id"]
    link = client.post(
        "/admin/pricing",
        json={"facility_id": ids["facility_id"], "sport_id": ids["sport_id"], "max_parallel": 1},
        headers=auth,
    )
    ids["link_id"] = link.json()["id"]
    hold = client.post(
        "/bookings",
        json={
            "facility_sport_id": ids["link_id"],
            "start_at": START,
            "caller_phone": "+919999999999",
            "caller_name": "Late Caller",
        },
        headers={"Idempotency-Key": str(uuid4()), **AGENT_HEADERS},
    )
    booking_id: str = hold.json()["id"]
    created = client.post("/payments/link", json={"booking_id": booking_id}, headers=AGENT_HEADERS)
    assert created.status_code == 201, created.text
    ids["booking_id"] = booking_id
    ids["rzp_link_id"] = created.json()["payment"]["razorpay_order_id"]
    return booking_id


def _post_webhook(client: TestClient, ids: dict[str, Any], payment_id: str) -> Any:  # noqa: ANN401
    event = _webhook(link_id=ids["rzp_link_id"], payment_id=payment_id, amount=PRICE)
    return client.post(
        "/webhooks/razorpay",
        content=event,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": _sign(event)},
    )


def _patch_late_payment_world(
    monkeypatch: pytest.MonkeyPatch, refunds: FakeRefundClient
) -> dict[str, list[str]]:
    """Fake Razorpay (links and refunds) and capture the messages the webhook sends."""
    import app.api.v1.webhooks.razorpay as webhook_module
    import app.services.hitl as hitl_service
    import app.services.payments as payments_service
    import app.services.whatsapp as whatsapp_service

    sent: dict[str, list[str]] = {"confirmed": [], "refunded": []}

    async def confirmed(*, booking: Booking) -> None:
        sent["confirmed"].append(str(booking.id))

    async def refunded(*, booking: Booking) -> None:
        sent["refunded"].append(str(booking.id))

    monkeypatch.setattr(payments_service, "_client", lambda _: FakeLinkClient())
    monkeypatch.setattr(hitl_service, "_refund_client", lambda _: refunds)
    monkeypatch.setattr(whatsapp_service, "configured", lambda: False)
    monkeypatch.setattr(webhook_module, "send_booking_confirmed", confirmed)
    monkeypatch.setattr(webhook_module, "send_late_payment_refunded", refunded)
    return sent


def test_payment_after_hold_expired_is_refunded_not_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refunds = FakeRefundClient()
    sent = _patch_late_payment_world(monkeypatch, refunds)
    pay_id = f"pay_late_{uuid4().hex[:10]}"
    ids: dict[str, Any] = {}
    try:
        with TestClient(app) as client:
            booking_id = _late_payment_setup(client, ids)
            _hold_has_expired(monkeypatch)

            first = _post_webhook(client, ids, pay_id)
            assert first.status_code == 200, first.text
            assert first.json()["status"] == "refunded"
            # A second webhook for the same payment (Razorpay sends two event types, and retries).
            replay = _post_webhook(client, ids, pay_id)
            assert replay.status_code == 200, replay.text
            assert replay.json()["status"] == "refunded"

        assert refunds.refunds == [{"payment_id": pay_id, "data": {"amount": PRICE}}]
        assert refunds.blocked_event_loop == [False]  # a slow Razorpay call must not stall the API
        assert sent == {"confirmed": [], "refunded": [booking_id]}  # told once, never "confirmed"
        assert asyncio.run(_db_state(booking_id)) == (
            "cancelled",
            PaymentStatus.REFUNDED.value,
            [RefundStatus.APPROVED.value],
        )
    finally:
        if ids:
            asyncio.run(
                cleanup(
                    facility_id=ids["facility_id"], sport_id=ids["sport_id"], link_id=ids["link_id"]
                )
            )


def test_late_payment_is_kept_and_retried_when_razorpay_refund_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = FakeRefundClient(fail=True)
    sent = _patch_late_payment_world(monkeypatch, broken)
    pay_id = f"pay_late_{uuid4().hex[:10]}"
    ids: dict[str, Any] = {}
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            booking_id = _late_payment_setup(client, ids)
            _hold_has_expired(monkeypatch)

            failed = _post_webhook(client, ids, pay_id)
            assert failed.status_code == 500, failed.text  # Razorpay retries a failed webhook

            # Nothing lost: the payment is on record and a refund is waiting for a human.
            assert asyncio.run(_db_state(booking_id)) == (
                "pending_payment",
                PaymentStatus.CAPTURED.value,
                [RefundStatus.PENDING_ADMIN.value],
            )
            assert sent == {"confirmed": [], "refunded": []}

            # Razorpay retries once its refund API is back: the same request is finished.
            working = FakeRefundClient()
            import app.services.hitl as hitl_service

            monkeypatch.setattr(hitl_service, "_refund_client", lambda _: working)
            retried = _post_webhook(client, ids, pay_id)
            assert retried.status_code == 200, retried.text

        assert working.refunds == [{"payment_id": pay_id, "data": {"amount": PRICE}}]
        assert asyncio.run(_db_state(booking_id)) == (
            "cancelled",
            PaymentStatus.REFUNDED.value,
            [RefundStatus.APPROVED.value],
        )
    finally:
        if ids:
            asyncio.run(
                cleanup(
                    facility_id=ids["facility_id"], sport_id=ids["sport_id"], link_id=ids["link_id"]
                )
            )


def test_webhook_rejects_bad_signature() -> None:
    event = _webhook(link_id="plink_missing", payment_id="pay_bad", amount=PRICE)
    with TestClient(app) as client:
        response = client.post(
            "/webhooks/razorpay",
            content=event,
            headers={"Content-Type": "application/json", "X-Razorpay-Signature": "bad"},
        )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_webhook_signature"


def test_create_payment_link_requires_agent_key() -> None:
    with TestClient(app) as client:
        response = client.post("/payments/link", json={"booking_id": str(uuid4())})
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_agent_key"
