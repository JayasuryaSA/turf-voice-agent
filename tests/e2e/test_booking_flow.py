"""The agent-less booking flow: catalogue -> availability -> hold -> cancel request.

Uses the real app over HTTP (TestClient) and the real Postgres. All rows are
deleted afterwards; unique slugs keep the test isolated.
"""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.db import SessionLocal, engine
from app.db.models import (
    Booking,
    BookingStatus,
    Facility,
    FacilitySport,
    Payment,
    RefundRequest,
    Slot,
    Sport,
)
from app.main import app
from tests.conftest import TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD, TEST_AGENT_KEY

DAY = "2030-01-07"  # a Monday, safely in the future
START = "2030-01-07T07:00:00+05:30"
OPEN_HOURS = {d: "06:00-09:00" for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
AGENT_HEADERS = {"X-Agent-Key": TEST_AGENT_KEY}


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


async def mark_confirmed(booking_id: str) -> None:
    """Stand-in for the Day 6 webhook, which confirms only after payment."""
    await engine.dispose()  # pooled connections belong to the TestClient's event loop
    try:
        async with SessionLocal() as session:
            async with session.begin():
                booking = await session.get(Booking, UUID(booking_id))
                assert booking is not None
                booking.status = BookingStatus.CONFIRMED
                booking.hold_expires_at = None
    finally:
        await engine.dispose()  # leave the pool empty for the TestClient's next request


def test_booking_flow() -> None:
    suffix = uuid4().hex[:8]
    facility_slug = f"e2e-ground-{suffix}"
    sport_slug = f"e2e-sport-{suffix}"
    facility_id: int | None = None
    sport_id: int | None = None
    link_id: int | None = None

    try:
        with TestClient(app) as client:
            # Admin endpoints must reject anonymous callers.
            assert client.get("/admin/facilities").status_code == 401

            login = client.post(
                "/admin/login",
                json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
            )
            assert login.status_code == 200, login.text
            auth = {"Authorization": f"Bearer {login.json()['access_token']}"}

            created = client.post(
                "/admin/facilities",
                json={
                    "slug": facility_slug,
                    "name": "E2E Ground",
                    "kind": "ground",
                    "open_hours": OPEN_HOURS,
                    "price_per_slot_paise": 100_000,
                },
                headers=auth,
            )
            assert created.status_code == 201, created.text
            facility_id = created.json()["id"]

            # An explicit null means "unchanged", not "clear a NOT NULL column".
            null_patch = client.patch(
                f"/admin/facilities/{facility_id}",
                json={"name": "E2E Ground Renamed", "price_per_slot_paise": None},
                headers=auth,
            )
            assert null_patch.status_code == 200, null_patch.text
            assert null_patch.json()["name"] == "E2E Ground Renamed"
            assert null_patch.json()["price_per_slot_paise"] == 100_000

            created_sport = client.post(
                "/admin/sports",
                json={"slug": sport_slug, "name": "E2E Football"},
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

            catalogue = client.get("/facilities")
            assert catalogue.status_code == 200, catalogue.text
            mine = next(f for f in catalogue.json() if f["slug"] == facility_slug)
            assert mine["sports"][0]["slug"] == sport_slug

            availability = client.get(
                "/slots",
                params={"facility_id": facility_id, "sport": sport_slug, "date": DAY},
            )
            assert availability.status_code == 200, availability.text
            assert any(o["start_at"].startswith(START) for o in availability.json())

            payload = {
                "facility_sport_id": link_id,
                "start_at": START,
                "caller_phone": "+919999999999",
                "caller_name": "E2E Caller",
            }
            # No idempotency key -> rejected, even with valid agent credentials.
            missing_key = client.post("/bookings", json=payload, headers=AGENT_HEADERS)
            assert missing_key.status_code == 422

            key = str(uuid4())
            hold_headers = {"Idempotency-Key": key, **AGENT_HEADERS}
            hold = client.post("/bookings", json=payload, headers=hold_headers)
            assert hold.status_code == 201, hold.text
            booking = hold.json()
            assert booking["status"] == "held"
            assert booking["idempotency_key"] == key

            replay = client.post("/bookings", json=payload, headers=hold_headers)
            assert replay.status_code == 201, replay.text
            assert replay.json()["id"] == booking["id"]

            status = client.get(f"/bookings/{booking['id']}", headers=AGENT_HEADERS)
            assert status.status_code == 200, status.text
            assert status.json()["caller_phone"] == "+919999999999"

            # A held booking has no captured payment to refund.
            early_cancel = client.post(
                f"/bookings/{booking['id']}/cancel-request",
                json={"reason": "Plans changed"},
                headers=AGENT_HEADERS,
            )
            assert early_cancel.status_code == 409, early_cancel.text
            assert early_cancel.json()["code"] == "booking_not_confirmed"

            asyncio.run(mark_confirmed(booking["id"]))

            admin_list = client.get(
                "/admin/bookings", params={"date": DAY, "facility_id": facility_id}, headers=auth
            )
            assert admin_list.status_code == 200, admin_list.text
            assert any(b["id"] == booking["id"] for b in admin_list.json())

            cancel = client.post(
                f"/bookings/{booking['id']}/cancel-request",
                json={"reason": "Plans changed"},
                headers=AGENT_HEADERS,
            )
            assert cancel.status_code == 201, cancel.text
            assert cancel.json()["status"] == "pending_admin"

            refunds = client.get("/admin/refunds", headers=auth)
            assert refunds.status_code == 200, refunds.text
            assert any(r["booking_id"] == booking["id"] for r in refunds.json())
    finally:
        if facility_id is not None and sport_id is not None and link_id is not None:
            asyncio.run(cleanup(facility_id=facility_id, sport_id=sport_id, link_id=link_id))
