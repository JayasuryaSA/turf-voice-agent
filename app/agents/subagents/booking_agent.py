"""Booking subagent: code-enforced collect -> confirm -> hold -> payment graph."""

from __future__ import annotations

from typing import Any

from app.agents import tools
from app.agents.graph import BookingGraph, build_booking_agent

# Tools the booking graph may call; enforced by its nodes, not by llm.bind_tools,
# so the explicit user confirmation before hold_slot cannot be skipped.
TOOLS = [
    tools.list_facilities_and_sports,
    tools.check_availability,
    tools.hold_slot,
    tools.send_payment_link,
    tools.escalate_to_human,
]


def build(model: Any | None = None) -> BookingGraph:  # noqa: ANN401
    return build_booking_agent(model)
