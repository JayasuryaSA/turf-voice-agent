"""Shared auto-escalation rules for the Day 10 subagents."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import AnyMessage, ToolMessage

from app.agents import tools

MAX_CLARIFICATION_TURNS = 3
HUMAN_REQUEST = re.compile(
    r"\b(?:talk|speak|connect|transfer|want|need)\b.*\b(?:human|manager|real person|admin)\b",
    re.IGNORECASE,
)
HUMAN_REPLY = "I've notified the admin. A human will reach out shortly."


def wants_human(text: str) -> bool:
    return bool(HUMAN_REQUEST.search(text))


def escalation_reason(
    *,
    text: str = "",
    prior_clarifications: int = 0,
    tool_error: BaseException | None = None,
) -> str | None:
    if wants_human(text):
        return "user_requested"
    if tool_error is not None:
        return "tool_execution_error"
    if prior_clarifications + 1 >= MAX_CLARIFICATION_TURNS:
        return "repeated_clarification"
    return None


def is_non_recoverable(msg: AnyMessage) -> bool:
    if not isinstance(msg, ToolMessage):
        return False
    if msg.status == "error":
        return True
    try:
        data = json.loads(str(msg.content))
    except (TypeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    return data.get("error") == "http_error" or (
        isinstance(data.get("status"), int) and data["status"] >= 500
    )


def escalate(reason: str, summary: str, caller_phone: str | None = None) -> Any:  # noqa: ANN401
    return tools.escalate_to_human.invoke(
        {"reason": reason, "summary": summary[:300], "caller_phone": caller_phone}
    )
