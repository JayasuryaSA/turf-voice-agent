"""Payment link + webhook tests (real Postgres for booking state)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.db.models import Booking, Facility, FacilitySport, Payment, Slot, Sport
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

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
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
