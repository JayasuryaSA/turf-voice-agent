"""Supervisor: classifies intent and delegates to one scoped subagent."""

from __future__ import annotations

from typing import Any, cast

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.state import AgentState
from app.agents.subagents import booking_agent, cancel_agent, info_agent
from app.agents.subagents.base import default_model, last_user_text, llm_json
from app.agents.subagents.escalation_policy import HUMAN_REPLY, escalate, escalation_reason

CONFIDENCE_THRESHOLD = 0.6
ROUTES = {"booking", "info", "cancel"}
SUPERVISOR_PROMPT = """You route a caller to one subagent for a turf booking assistant.
Return JSON only with keys: route, confidence.
route must be one of:
- booking: wants to check availability or make a booking
- cancel: wants to cancel an existing booking
- info: asks about facilities, sports, prices, rules or general info
confidence: float between 0 and 1 for the top choice.
If unclear, still return your best guess with low confidence; never guess facts."""

SupervisorGraph = CompiledStateGraph[AgentState, None, AgentState, AgentState]


def build_supervisor(
    model: Any | None = None, checkpointer: Any | None = None  # noqa: ANN401
) -> SupervisorGraph:
    llm = default_model(model)

    def guard(state: AgentState) -> dict[str, Any]:
        reason = escalation_reason(
            text=last_user_text(state.get("messages", [])),
            prior_clarifications=int(state.get("clarification_turns", 0)),
        )
        if reason:
            return {"escalation_reason": reason}
        if not state.get("done") and state.get("stage") in {"collect", "confirm"}:
            # Resume the in-flight booking without re-classifying short replies like "yes".
            return {"route": "booking"}
        return {}

    def classify(state: AgentState) -> dict[str, Any]:
        if state.get("escalation_reason"):
            return {}
        data = llm_json(llm, SUPERVISOR_PROMPT, state.get("messages", []))
        route = data.get("route")
        try:
            confidence = float(data.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < CONFIDENCE_THRESHOLD or route not in ROUTES:
            return {
                "route": "escalate",
                "confidence": confidence,
                "escalation_reason": (
                    "low_confidence" if confidence < CONFIDENCE_THRESHOLD else "no_route"
                ),
            }
        return {"route": route, "confidence": confidence}

    def escalated(state: AgentState) -> dict[str, Any]:
        reason = str(state.get("escalation_reason") or "low_confidence")
        escalate(reason, last_user_text(state.get("messages", [])))
        return {
            "route": "escalate",
            "messages": [AIMessage(content=HUMAN_REPLY)],
            "done": True,
            "clarification_turns": 0,
        }

    graph: Any = StateGraph(AgentState)
    graph.add_node("guard", guard)
    graph.add_node("classify", classify)
    graph.add_node("booking", booking_agent.build(model))
    graph.add_node("info", info_agent.build(model))
    graph.add_node("cancel", cancel_agent.build(model))
    graph.add_node("escalate", escalated)
    graph.add_edge(START, "guard")
    def after_guard(state: AgentState) -> str:
        if state.get("escalation_reason"):
            return "escalate"
        if state.get("route") == "booking" and state.get("stage") in {"collect", "confirm"}:
            return "booking"
        return "classify"

    graph.add_conditional_edges(
        "guard",
        after_guard,
        {"escalate": "escalate", "booking": "booking", "classify": "classify"},
    )
    graph.add_conditional_edges(
        "classify",
        lambda state: str(state.get("route") or "escalate"),
        {"booking": "booking", "info": "info", "cancel": "cancel", "escalate": "escalate"},
    )
    for node in ("booking", "info", "cancel", "escalate"):
        graph.add_edge(node, END)
    return cast(SupervisorGraph, graph.compile(checkpointer=checkpointer or MemorySaver()))


def run_turn(
    agent: SupervisorGraph,
    messages: list[dict[str, str]],
    user_text: str,
    *,
    thread_id: str = "cli",
) -> tuple[str, list[dict[str, str]]]:
    result = agent.invoke(
        {"messages": [HumanMessage(content=user_text)]},
        config={"configurable": {"thread_id": thread_id}},
    )
    reply = "(no response)"
    for msg in reversed(result.get("messages", [])):
        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
            reply = msg.content
            break
    return reply, [
        *messages,
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": reply},
    ]
