"""Booking subagent: deterministic collect -> confirm -> hold -> payment state machine."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents import tools
from app.agents.state import AgentState
from app.core.config import settings

LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))
PROMPTS = Path(__file__).parent / "prompts"
REQUIRED_BOOKING = ("facility_slug", "sport_slug", "day", "start_at", "caller_name", "caller_phone")
BookingGraph = CompiledStateGraph[AgentState, None, AgentState, AgentState]
_CHECKPOINTER_CMS: list[Any] = []


def _prompt(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8").strip()


def _now() -> str:
    return datetime.now(LOCAL_TZ).isoformat()


def _model(model: Any | None = None) -> Any:  # noqa: ANN401
    return model or ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key.get_secret_value(),
        temperature=0,
    )


def _last_user_text(messages: list[AnyMessage]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


def _json_from_text(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _llm_json(model: Any, system: str, messages: list[AnyMessage]) -> dict[str, Any]:  # noqa: ANN401
    response = model.invoke([SystemMessage(content=system), *messages])
    content = response.content
    if isinstance(content, str):
        return _json_from_text(content)
    if isinstance(content, list):
        parts = [p.get("text", "") for p in content if isinstance(p, dict)]
        return _json_from_text("".join(parts))
    return {}


def _merge(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: data[k] for k in keys if isinstance(data.get(k), str) and data[k]}


def build_booking_agent(model: Any | None = None) -> BookingGraph:  # noqa: ANN401
    llm = _model(model)

    def collect(state: AgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        known = {k: dict(state).get(k) for k in [*REQUIRED_BOOKING, "booking_id"]}
        data = _llm_json(
            llm,
            _prompt("collect.md").format(known=json.dumps(known, ensure_ascii=False))
            + f"\nCurrent date/time: {_now()} (Asia/Kolkata).",
            messages,
        )
        updates = _merge(data, *REQUIRED_BOOKING)
        missing = [k for k in REQUIRED_BOOKING if not updates.get(k)]
        prior = int(state.get("clarification_turns", 0))
        if not missing:
            summary = (
                f"Please confirm: {updates['sport_slug']} at {updates['facility_slug']} "
                f"on {updates['day']} {updates['start_at']} for {updates['caller_name']} "
                f"({updates['caller_phone']}). Reply 'yes' to proceed or tell me what to change."
            )
            return {
                **updates,
                "stage": "confirm",
                "clarification_turns": 0,
                "messages": [AIMessage(content=summary)],
            }
        reply = str(data.get("reply") or "Please share the missing booking details.")
        return {
            **updates,
            "stage": "collect",
            "clarification_turns": prior + 1,
            "needs_clarification": True,
            "messages": [AIMessage(content=reply)],
        }

    def confirm(state: AgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        details = {k: dict(state).get(k) for k in REQUIRED_BOOKING}
        data = _llm_json(
            llm,
            _prompt("confirm.md").format(details=json.dumps(details, ensure_ascii=False)),
            messages,
        )
        if data.get("confirmed"):
            return {"confirmed": True, "clarification_turns": 0, "stage": "hold"}
        reply = str(
            data.get("reply") or "Please reply with 'yes' to confirm, or tell me what to change."
        )
        return {
            "confirmed": False,
            "stage": "confirm",
            "clarification_turns": int(state.get("clarification_turns", 0)) + 1,
            "needs_clarification": True,
            "messages": [AIMessage(content=reply)],
        }

    def hold(state: AgentState) -> dict[str, Any]:
        values = dict(state)
        missing = [k for k in REQUIRED_BOOKING if not values.get(k)]
        if missing:
            return {
                "stage": "collect",
                "confirmed": False,
                "messages": [
                    AIMessage(
                        content=f"Missing details: {', '.join(missing)}. Please provide them."
                    )
                ],
            }

        avail = tools.check_availability.invoke(
            {
                "facility_slug": values["facility_slug"],
                "sport_slug": values["sport_slug"],
                "day": values["day"],
            }
        )
        if isinstance(avail, dict) and "error" in avail:
            return {
                "stage": "collect",
                "confirmed": False,
                "messages": [
                    AIMessage(
                        content=(
                            "I couldn't check availability: "
                            f"{avail.get('message', 'error')}. Please confirm details."
                        )
                    )
                ],
            }
        sport = avail.get("sport") if isinstance(avail, dict) else None
        facility_sport_id = sport.get("facility_sport_id") if isinstance(sport, dict) else None
        if not facility_sport_id:
            return {
                "stage": "collect",
                "confirmed": False,
                "messages": [
                    AIMessage(
                        content=(
                            "I couldn't find that facility/sport. "
                            "Please choose from available options."
                        )
                    )
                ],
            }

        result = tools.hold_slot.invoke(
            {
                "facility_sport_id": facility_sport_id,
                "start_at": values["start_at"],
                "caller_phone": values["caller_phone"],
                "caller_name": values["caller_name"],
            }
        )
        if isinstance(result, dict) and "error" in result:
            return {
                "stage": "collect",
                "confirmed": False,
                "messages": [
                    AIMessage(
                        content=(
                            "Couldn't hold the slot: "
                            f"{result.get('message', result.get('error'))}. "
                            "Want to try another time?"
                        )
                    )
                ],
            }
        booking_id = result.get("id") if isinstance(result, dict) else None
        return {
            "booking_id": booking_id,
            "stage": "payment",
            "messages": [
                AIMessage(content=f"Slot held (booking {booking_id}). Creating payment link...")
            ],
        }

    def payment(state: AgentState) -> dict[str, Any]:
        # The call ends here; the Razorpay webhook confirms the booking later.
        booking_id = state.get("booking_id")
        if not booking_id:
            return {
                "stage": "close",
                "done": True,
                "hangup": True,
                "messages": [AIMessage(content="Missing booking id; please try again. Goodbye.")],
            }
        result = tools.send_payment_link.invoke({"booking_id": booking_id})
        if isinstance(result, dict) and "error" in result:
            return {
                "stage": "close",
                "done": True,
                "hangup": True,
                "messages": [
                    AIMessage(
                        content=(
                            f"Booking held ({booking_id}) but payment link failed: "
                            f"{result.get('message', result.get('error'))}. "
                            "Please contact admin. Goodbye."
                        )
                    )
                ],
            }
        url = result.get("short_url") if isinstance(result, dict) else None
        msg = (
            f"Payment link: {url}. Please pay to confirm the booking. Goodbye!"
            if url
            else "Payment link created. Please pay to confirm the booking. Goodbye!"
        )
        return {
            "stage": "close",
            "done": True,
            "hangup": True,
            "messages": [AIMessage(content=msg)],
        }

    def resume_booking(state: AgentState) -> str:
        return "confirm" if state.get("stage") == "confirm" else "collect"

    def after_confirm(state: AgentState) -> str:
        return "hold" if state.get("confirmed") else "end"

    def after_hold(state: AgentState) -> str:
        return "payment" if state.get("stage") == "payment" else "end"

    graph: Any = StateGraph(AgentState)
    graph.add_node("collect", collect)
    graph.add_node("confirm", confirm)
    graph.add_node("hold", hold)
    graph.add_node("payment", payment)
    graph.add_conditional_edges(START, resume_booking, {"collect": "collect", "confirm": "confirm"})
    graph.add_edge("collect", END)
    graph.add_conditional_edges("confirm", after_confirm, {"hold": "hold", "end": END})
    graph.add_conditional_edges("hold", after_hold, {"payment": "payment", "end": END})
    graph.add_edge("payment", END)
    return cast(BookingGraph, graph.compile())


def build_postgres_checkpointer() -> PostgresSaver:
    # psycopg accepts postgresql://; strip SQLAlchemy driver suffix.
    dsn = settings.app_database_url.get_secret_value().replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )
    cm = PostgresSaver.from_conn_string(dsn)
    saver = cm.__enter__()
    saver.setup()
    # shortcut: keep the connection context manager alive for the process lifetime
    _CHECKPOINTER_CMS.append(cm)
    return saver
