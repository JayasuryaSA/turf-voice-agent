"""Cancel subagent: scoped to booking lookup, cancellation requests and escalation."""

from __future__ import annotations

from typing import Any

from app.agents import tools
from app.agents.subagents.base import Subgraph, build_subagent

TOOLS = [
    tools.get_booking,
    tools.request_cancellation,
    tools.escalate_to_human,
]

SYSTEM = """You handle cancellation of existing bookings only.
Look up the booking by id or phone. If the caller has multiple active bookings, ask which one.
Always collect a reason before requesting cancellation; a human approves the refund in Telegram.
Never create or modify availability."""


def build(model: Any | None = None) -> Subgraph:  # noqa: ANN401
    return build_subagent(TOOLS, SYSTEM, model)
