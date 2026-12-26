"""Agent-key auth: only the voice worker may use the booking endpoints."""

from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import TEST_AGENT_KEY

client = TestClient(app)
GOOD = {"X-Agent-Key": TEST_AGENT_KEY}
PAYLOAD = {
    "facility_sport_id": 1,
    "start_at": "2030-01-07T07:00:00+05:30",
    "caller_phone": "+919999999999",
    "caller_name": "Ravi",
}


def test_hold_rejects_missing_agent_key() -> None:
    response = client.post(
        "/bookings", json=PAYLOAD, headers={"Idempotency-Key": str(uuid4())}
    )
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_agent_key"


def test_hold_rejects_wrong_agent_key() -> None:
    response = client.post(
        "/bookings",
        json=PAYLOAD,
        headers={"Idempotency-Key": str(uuid4()), "X-Agent-Key": "not-the-key"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_agent_key"


def test_booking_status_rejects_missing_agent_key() -> None:
    response = client.get(f"/bookings/{uuid4()}")
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_agent_key"


def test_cancel_request_rejects_missing_agent_key() -> None:
    response = client.post(
        f"/bookings/{uuid4()}/cancel-request", json={"reason": "Plans changed"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_agent_key"


def test_catalogue_and_availability_stay_open() -> None:
    # One portal/event loop for both requests, or the pooled asyncpg connection
    # from the first request is bound to a loop the second request cannot use.
    with TestClient(app) as db_client:
        facilities = db_client.get("/facilities")
        slots = db_client.get(
            "/slots",
            params={"facility_id": 999_999, "sport": "football", "date": "2030-01-07"},
        )
    assert facilities.status_code == 200
    assert slots.status_code == 404  # no agent key needed; facility just absent
