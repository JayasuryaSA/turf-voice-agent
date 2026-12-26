"""LangChain tools: thin HTTP clients to this app's own API.

The agent never touches the DB directly. This keeps one brain in one place.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import httpx
import structlog
from langchain_core.tools import tool

from app.core.config import settings

logger = structlog.get_logger(__name__)


def _headers(*, agent: bool = False, idempotency_key: str | None = None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if agent:
        headers["X-Agent-Key"] = settings.agent_api_key.get_secret_value()
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def _url(path: str) -> str:
    return settings.app_base_url.rstrip("/") + path


def _request(
    method: str,
    path: str,
    *,
    agent: bool = False,
    idempotency_key: str | None = None,
    params: dict[str, Any] | None = None,
    json: dict[str, Any] | None = None,
) -> dict[str, Any] | list[Any]:
    started = time.perf_counter()
    try:
        response = httpx.request(
            method,
            _url(path),
            headers=_headers(agent=agent, idempotency_key=idempotency_key),
            params=params,
            json=json,
            timeout=20.0,
        )
    except httpx.HTTPError as exc:
        return {"error": "http_error", "message": str(exc)}
    finally:
        # Shows which tool a slow turn was waiting on.
        logger.info(
            "agent.tool", method=method, path=path, ms=round((time.perf_counter() - started) * 1000)
        )

    try:
        body: Any = response.json()
    except ValueError:
        body = {"raw": response.text}

    if response.is_error:
        if isinstance(body, dict):
            return {"error": body.get("code", "http_error"), "status": response.status_code, **body}
        return {"error": "http_error", "status": response.status_code, "body": body}
    if isinstance(body, (dict, list)):
        return body
    return {"data": body}


def _resolve_facility_sport(facility_slug: str, sport_slug: str) -> dict[str, Any]:
    facilities = _request("GET", "/facilities")
    if isinstance(facilities, dict) and "error" in facilities:
        return facilities
    if not isinstance(facilities, list):
        return {"error": "bad_response", "message": "Unexpected facilities response"}

    for facility in facilities:
        if facility.get("slug") != facility_slug:
            continue
        for sport in facility.get("sports", []):
            if sport.get("slug") == sport_slug:
                return {
                    "facility_id": facility["id"],
                    "facility_name": facility.get("name"),
                    "facility_sport_id": sport["facility_sport_id"],
                    "sport_name": sport.get("name"),
                }
        return {
            "error": "sport_not_found",
            "message": f"Sport '{sport_slug}' not found at facility",
        }
    return {"error": "facility_not_found", "message": f"Facility '{facility_slug}' not found"}


@tool
def list_facilities_and_sports() -> dict[str, Any] | list[Any]:
    """List active facilities and the sports offered at each facility."""
    return _request("GET", "/facilities")


@tool
def check_availability(facility_slug: str, sport_slug: str, day: str) -> dict[str, Any]:
    """Check 1-hour availability for a facility+sport on a day (YYYY-MM-DD)."""
    try:
        day_value = date.fromisoformat(day)
    except ValueError:
        return {"error": "invalid_date", "message": "day must be YYYY-MM-DD"}

    resolved = _resolve_facility_sport(facility_slug, sport_slug)
    if "error" in resolved:
        return resolved

    slots = _request(
        "GET",
        "/slots",
        params={
            "facility_id": resolved["facility_id"],
            "sport": sport_slug,
            "date": day_value.isoformat(),
        },
    )
    if isinstance(slots, dict) and "error" in slots:
        return slots
    return {
        "facility": {
            "id": resolved["facility_id"],
            "slug": facility_slug,
            "name": resolved.get("facility_name"),
        },
        "sport": {
            "slug": sport_slug,
            "name": resolved.get("sport_name"),
            "facility_sport_id": resolved["facility_sport_id"],
        },
        "date": day_value.isoformat(),
        "slots": slots,
    }


@tool
def hold_slot(
    facility_sport_id: int,
    start_at: str,
    caller_phone: str,
    caller_name: str,
) -> dict[str, Any] | list[Any]:
    """Hold a slot for 10 minutes. start_at must be ISO-8601 with timezone offset."""
    return _request(
        "POST",
        "/bookings",
        agent=True,
        idempotency_key=str(uuid4()),
        json={
            "facility_sport_id": facility_sport_id,
            "start_at": start_at,
            "caller_phone": caller_phone,
            "caller_name": caller_name,
        },
    )


@tool
def send_payment_link(
    booking_id: str, telegram_handle: str | None = None
) -> dict[str, Any] | list[Any]:
    """Create a Razorpay payment link for a held booking and send it to the caller."""
    # shortcut: telegram_handle is ignored; delivery uses OpenWA (caller phone) or admin Telegram.
    _ = telegram_handle
    return _request("POST", "/payments/link", agent=True, json={"booking_id": booking_id})


@tool
def get_booking(booking_id_or_phone: str) -> dict[str, Any] | list[Any]:
    """Get booking by UUID, or list bookings by caller phone number."""
    try:
        UUID(booking_id_or_phone)
    except ValueError:
        return _request(
            "GET", "/bookings/lookup", agent=True, params={"phone": booking_id_or_phone}
        )
    return _request("GET", f"/bookings/{booking_id_or_phone}", agent=True)


@tool
def request_cancellation(booking_id: str, reason: str) -> dict[str, Any] | list[Any]:
    """Request cancellation for a confirmed booking. A human approves the refund in Telegram."""
    return _request(
        "POST",
        f"/bookings/{booking_id}/cancel-request",
        agent=True,
        json={"reason": reason},
    )


@tool
def escalate_to_human(
    reason: str, summary: str, caller_phone: str | None = None
) -> dict[str, Any] | list[Any]:
    """Escalate to a human admin via Telegram when the agent cannot safely help."""
    return _request(
        "POST",
        "/escalations",
        agent=True,
        json={
            "caller_phone": caller_phone,
            "reason": reason,
            "summary": summary,
            "transcript_snippet": [],
        },
    )


@tool
def search_turf_info(query: str, tag: str | None = None) -> dict[str, Any] | list[Any]:
    """Search turf knowledge base (rules, FAQs, pricing, policies). Returns cited chunks."""
    params: dict[str, Any] = {"q": query, "k": 3}
    if tag:
        params["tag"] = tag
    return _request("GET", "/kb/search", params=params)


ALL_TOOLS = [
    list_facilities_and_sports,
    check_availability,
    hold_slot,
    send_payment_link,
    get_booking,
    request_cancellation,
    escalate_to_human,
    search_turf_info,
]

