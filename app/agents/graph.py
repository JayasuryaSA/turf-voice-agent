"""LangGraph booking agent.

Graph owns the flow; the LLM only classifies intent and extracts/confirms fields.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents import tools
from app.agents.state import AgentState
from app.core.config import settings

LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))
PROMPTS = Path(__file__).parent / "prompts"
REQUIRED_BOOKING = ("facility_slug", "sport_slug", "day", "start_at", "caller_name", "caller_phone")
INTENTS = {"book", "cancel", "info", "escalate", "unknown"}
CompiledAgent = CompiledStateGraph[AgentState, None, AgentState, AgentState]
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


def _state_dict(state: AgentState) -> dict[str, Any]:
    return dict(state)


def _merge(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: data[k] for k in keys if isinstance(data.get(k), str) and data[k]}


def build_graph(model: Any | None = None, checkpointer: Any | None = None) -> CompiledAgent:  # noqa: ANN401
    llm = _model(model)

    def detect_intent(state: AgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        data = _llm_json(
            llm,
            _prompt("detect_intent.md") + f"\nCurrent date/time: {_now()} (Asia/Kolkata).",
            messages,
        )
        intent = data.get("intent") if data.get("intent") in INTENTS else "unknown"
        reply = str(data.get("reply") or "How can I help you with turf booking today?")
        base: dict[str, Any] = {
            "intent": intent,
            "facility_slug": None,
            "sport_slug": None,
            "day": None,
            "start_at": None,
            "caller_name": None,
            "caller_phone": None,
            "booking_id": None,
            "reason": None,
            "confirmed": False,
            "done": False,
            "hangup": False,
        }
        if intent == "book":
            return {**base, "stage": "collect"}
        if intent == "cancel":
            return {**base, "stage": "cancel"}
        if intent == "info":
            return {**base, "stage": "info"}
        if intent == "escalate":
            tools.escalate_to_human.invoke(
                {"reason": "user_requested", "summary": _last_user_text(messages)[:300]}
            )
            return {
                **base,
                "stage": "close",
                "done": True,
                "messages": [
                    AIMessage(content="I've notified the admin. A human will reach out shortly.")
                ],
            }
        # Greet/unknown: reply warmly and wait for the next message.
        return {**base, "stage": "greet", "messages": [AIMessage(content=reply)]}

    def collect(state: AgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        known = {k: _state_dict(state).get(k) for k in [*REQUIRED_BOOKING, "booking_id"]}
        data = _llm_json(
            llm,
            _prompt("collect.md").format(known=json.dumps(known, ensure_ascii=False))
            + f"\nCurrent date/time: {_now()} (Asia/Kolkata).",
            messages,
        )
        updates = _merge(data, *REQUIRED_BOOKING)
        missing = [k for k in REQUIRED_BOOKING if not updates.get(k)]
        if not missing:
            summary = (
                f"Please confirm: {updates['sport_slug']} at {updates['facility_slug']} "
                f"on {updates['day']} {updates['start_at']} for {updates['caller_name']} "
                f"({updates['caller_phone']}). Reply 'yes' to proceed or tell me what to change."
            )
            return {**updates, "stage": "confirm", "messages": [AIMessage(content=summary)]}
        reply = str(data.get("reply") or "Please share the missing booking details.")
        return {**updates, "stage": "collect", "messages": [AIMessage(content=reply)]}

    def confirm(state: AgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        details = {k: _state_dict(state).get(k) for k in REQUIRED_BOOKING}
        data = _llm_json(
            llm,
            _prompt("confirm.md").format(details=json.dumps(details, ensure_ascii=False)),
            messages,
        )
        if data.get("confirmed"):
            return {"confirmed": True, "stage": "hold"}
        reply = str(
            data.get("reply") or "Please reply with 'yes' to confirm, or tell me what to change."
        )
        return {"confirmed": False, "stage": "confirm", "messages": [AIMessage(content=reply)]}

    def hold(state: AgentState) -> dict[str, Any]:
        values = _state_dict(state)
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

    def cancel(state: AgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        known = {k: _state_dict(state).get(k) for k in ("booking_id", "caller_phone", "reason")}
        data = _llm_json(
            llm,
            _prompt("cancel.md").format(known=json.dumps(known, ensure_ascii=False)),
            messages,
        )
        updates = _merge(data, "booking_id", "caller_phone", "reason")
        ready = (
            bool(data.get("ready"))
            and bool(updates.get("reason"))
            and bool(updates.get("booking_id") or updates.get("caller_phone"))
        )
        if not ready:
            reply = str(
                data.get("reply")
                or "Please share booking id or phone number and the cancellation reason."
            )
            return {**updates, "stage": "cancel", "messages": [AIMessage(content=reply)]}

        booking_id = updates.get("booking_id")
        if not booking_id and updates.get("caller_phone"):
            found = tools.get_booking.invoke({"booking_id_or_phone": updates["caller_phone"]})
            if isinstance(found, list) and found and isinstance(found[0], dict):
                booking_id = str(found[0].get("id"))
            elif isinstance(found, dict) and found.get("id"):
                booking_id = str(found["id"])
        if not booking_id:
            return {
                **updates,
                "stage": "cancel",
                "messages": [
                    AIMessage(content="I couldn't find that booking. Please share the booking ID.")
                ],
            }

        result = tools.request_cancellation.invoke(
            {"booking_id": booking_id, "reason": updates["reason"]}
        )
        if isinstance(result, dict) and "error" in result:
            return {
                **updates,
                "booking_id": booking_id,
                "stage": "close",
                "done": True,
                "messages": [
                    AIMessage(
                        content=(
                            "Cancellation request failed: "
                            f"{result.get('message', result.get('error'))}"
                        )
                    )
                ],
            }
        return {
            **updates,
            "booking_id": booking_id,
            "stage": "close",
            "done": True,
            "messages": [
                AIMessage(
                    content="Cancellation requested. Refund will be processed after admin approval."
                )
            ],
        }

    def info(state: AgentState) -> dict[str, Any]:
        question = _last_user_text(state.get("messages", []))
        result = tools.list_facilities_and_sports.invoke({})
        kb = tools.search_turf_info.invoke({"query": question})
        if isinstance(result, list) and result:
            names: list[str] = []
            for facility in result:
                if not isinstance(facility, dict):
                    continue
                sports = ", ".join(
                    s.get("name", "") for s in facility.get("sports", []) if isinstance(s, dict)
                )
                names.append(
                    f"{facility.get('name')}: {sports}" if sports else str(facility.get("name"))
                )
            reply = "Available: " + "; ".join(names) + "."
        else:
            reply = "I couldn't fetch facility info right now."
        if isinstance(kb, dict) and kb.get("status") == "not_indexed":
            reply += " (Rules/FAQ search comes next.)"
        return {"stage": "close", "done": True, "messages": [AIMessage(content=reply)]}

    def route_start(state: AgentState) -> str:
        stage = state.get("stage")
        if not state.get("done") and stage in {"collect", "confirm", "cancel"}:
            return str(stage)
        return "detect_intent"

    def after_detect(state: AgentState) -> str:
        stage = state.get("stage")
        return stage if stage in {"collect", "cancel", "info"} else "end"

    def after_confirm(state: AgentState) -> str:
        return "hold" if state.get("confirmed") else "end"

    def after_hold(state: AgentState) -> str:
        return "payment" if state.get("stage") == "payment" else "end"

    graph = StateGraph(AgentState)
    graph.add_node("detect_intent", detect_intent)
    graph.add_node("collect", collect)
    graph.add_node("confirm", confirm)
    graph.add_node("hold", hold)
    graph.add_node("payment", payment)
    graph.add_node("cancel", cancel)
    graph.add_node("info", info)

    graph.add_conditional_edges(
        START,
        route_start,
        {
            "detect_intent": "detect_intent",
            "collect": "collect",
            "confirm": "confirm",
            "cancel": "cancel",
        },
    )
    graph.add_conditional_edges(
        "detect_intent",
        after_detect,
        {"collect": "collect", "cancel": "cancel", "info": "info", "end": END},
    )
    graph.add_edge("collect", END)
    graph.add_conditional_edges("confirm", after_confirm, {"hold": "hold", "end": END})
    graph.add_conditional_edges("hold", after_hold, {"payment": "payment", "end": END})
    graph.add_edge("payment", END)
    graph.add_edge("cancel", END)
    graph.add_edge("info", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver())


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


def build_agent(model: Any | None = None, checkpointer: Any | None = None) -> CompiledAgent:  # noqa: ANN401
    return build_graph(model=model, checkpointer=checkpointer)


def run_turn(
    agent: CompiledAgent,
    messages: list[dict[str, str]],
    user_text: str,
    *,
    thread_id: str = "cli",
) -> tuple[str, list[dict[str, str]]]:
    result = agent.invoke(
        {"messages": [HumanMessage(content=user_text)]},
        config={"configurable": {"thread_id": thread_id}},
    )
    reply = _last_ai_text(result.get("messages", []))
    return reply, [
        *messages,
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": reply},
    ]


def _last_ai_text(messages: list[AnyMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            content = message.content
            if isinstance(content, str) and content.strip():
                return content
            if isinstance(content, list):
                parts = [p.get("text", "") for p in content if isinstance(p, dict)]
                text = "".join(parts).strip()
                if text:
                    return text
    return "(no response)"
