"""Text-first booking agent (Gemini + LangChain tools)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from langchain.agents import create_agent
from langchain_google_genai import ChatGoogleGenerativeAI

from app.agents.tools import ALL_TOOLS
from app.core.config import settings

LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))


def _system_prompt(now: datetime | None = None) -> str:
    current = now or datetime.now(LOCAL_TZ)
    return (
        "You are a turf booking assistant for a single location.\n"
        f"Current date/time: {current.isoformat()} (Asia/Kolkata).\n"
        "Use tools for facts; do not guess availability, prices, or booking IDs.\n"
        "Booking flow: find facility+sport, confirm the date, check availability, collect caller "
        "name and phone, then hold the slot, then create/send the payment link. "
        "Payment confirms the booking.\n"
        "If date, name, or phone is missing, ask for it before holding. Do not assume the date. "
        "Phone numbers are India-only; a 10-digit number is fine.\n"
        "If the user asks to cancel a confirmed booking, ask for booking id/phone and reason, "
        "then request cancellation (refund needs human approval).\n"
        "If you cannot safely help or the user asks for a human, use escalate_to_human.\n"
        "Keep replies short and clear."
    )


def build_agent(model: Any | None = None) -> Any:  # noqa: ANN401
    llm = model or ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key.get_secret_value(),
        temperature=0,
    )
    return create_agent(model=llm, tools=ALL_TOOLS, system_prompt=_system_prompt())


def run_turn(
    agent: Any, messages: list[dict[str, str]], user_text: str  # noqa: ANN401
) -> tuple[str, list[dict[str, str]]]:
    next_messages = [*messages, {"role": "user", "content": user_text}]
    result = agent.invoke({"messages": next_messages})
    result_messages = result.get("messages", next_messages)
    reply = _last_ai_text(result_messages)
    # Keep a plain message history for the CLI.
    return reply, [*next_messages, {"role": "assistant", "content": reply}]


def _last_ai_text(messages: list[Any]) -> str:
    for message in reversed(messages):
        content = getattr(message, "content", None)
        if getattr(message, "type", None) == "ai" and content:
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = [part.get("text", "") for part in content if isinstance(part, dict)]
                text = "".join(parts).strip()
                if text:
                    return text
    return "(no response)"
