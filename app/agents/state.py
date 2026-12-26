from __future__ import annotations

from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

Intent = Literal["book", "cancel", "info", "escalate", "unknown"]
Route = Literal["booking", "info", "cancel", "other", "clarify", "escalate"]
Stage = Literal["greet", "collect", "confirm", "hold", "payment", "cancel", "info", "close"]


class AgentState(TypedDict, total=False):
    """Single state shared by the supervisor and every subagent."""

    messages: Annotated[list[AnyMessage], add_messages]
    stage: Stage
    intent: Intent
    route: Route
    confidence: float
    escalation_reason: str | None
    clarification_turns: int
    needs_clarification: bool
    facility_slug: str | None
    sport_slug: str | None
    day: str | None  # YYYY-MM-DD
    start_at: str | None  # ISO-8601 with timezone
    caller_name: str | None
    caller_phone: str | None
    booking_id: str | None
    reason: str | None
    confirmed: bool
    done: bool
    hangup: bool
