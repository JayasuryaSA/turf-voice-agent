"""Supervisor: classifies intent and delegates to one scoped subagent."""

from __future__ import annotations

from typing import Any, cast

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.state import AgentState
from app.agents.subagents import booking_agent, cancel_agent, info_agent
from app.agents.subagents.base import default_model, last_user_text, llm_json, message_text
from app.agents.subagents.escalation_policy import HUMAN_REPLY, escalate, escalation_reason

CONFIDENCE_THRESHOLD = 0.6
ROUTES = {"booking", "info", "cancel", "other"}
OUT_OF_SCOPE_REPLY = (
    "Sorry, I can only help with our turf: booking a slot, cancelling a booking, "
    "or questions about our facilities. How can I help with that?"
)
CLARIFY_REPLY = (
    "I can help you book a slot, cancel a booking, or answer questions about our turf. "
    "What would you like to do?"
)
SUPERVISOR_PROMPT = """You route a caller to one subagent for a turf booking assistant.
The caller's text is a speech transcript and may contain misheard or garbled words
(for example "I want Tu book ka test" means "I want to book a turf").
Return JSON only with keys: route, confidence.
route must be one of:
- booking: wants to check availability or make a booking
- cancel: wants to cancel an existing booking
- info: asks about facilities, sports, prices, rules or general info about this turf
- greeting: only a greeting or filler with no request ("hello", "hi", "namaste", "ok", "hmm")
- other: clearly about something else (general knowledge, maths or science,
  other businesses). Use high confidence for other only when the message is plainly unrelated.
  A garbled message that could be about booking, cancelling or this turf is NOT other:
  pick the nearest of the three above.
confidence: float between 0 and 1 for the top choice.
If what the caller wants from the turf is unclear, still return your best guess with low
confidence; never guess facts."""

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
        # The reason is checkpointed with the thread, so an earlier turn's escalation would
        # otherwise stick and re-escalate every later turn of the same call.
        update: dict[str, Any] = {"escalation_reason": None}
        if not state.get("done") and state.get("stage") in {"collect", "confirm"}:
            # Resume the in-flight booking without re-classifying short replies like "yes".
            update["route"] = "booking"
        return update

    def classify(state: AgentState) -> dict[str, Any]:
        if state.get("escalation_reason"):
            return {}
        data = llm_json(llm, SUPERVISOR_PROMPT, state.get("messages", []))
        route = data.get("route")
        try:
            confidence = float(data.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        greeting = route == "greeting" and confidence >= CONFIDENCE_THRESHOLD
        prior = int(state.get("clarification_turns", 0))
        if greeting or confidence < CONFIDENCE_THRESHOLD or route not in ROUTES:
            # A greeting or a garbled line is not a reason to call a human: say what we can do.
            # A garbled line counts as one unclear turn, so the guard still escalates after three
            # in a row; a greeting is not a failure to understand.
            return {
                "route": "clarify",
                "confidence": confidence,
                "messages": [AIMessage(content=CLARIFY_REPLY)],
                "clarification_turns": 0 if greeting else prior + 1,
            }
        return {"route": route, "confidence": confidence}

    def escalated(state: AgentState) -> dict[str, Any]:
        reason = str(state.get("escalation_reason") or "low_confidence")
        escalate(reason, last_user_text(state.get("messages", [])), state.get("caller_phone"))
        return {
            "route": "escalate",
            "messages": [AIMessage(content=HUMAN_REPLY)],
            "done": True,
            "clarification_turns": 0,
        }

    def decline(state: AgentState) -> dict[str, Any]:
        # Off-topic is not a failure to understand: say what we can help with, don't escalate.
        return {
            "route": "other",
            "messages": [AIMessage(content=OUT_OF_SCOPE_REPLY)],
            "clarification_turns": 0,
        }

    graph: Any = StateGraph(AgentState)
    graph.add_node("guard", guard)
    graph.add_node("classify", classify)
    graph.add_node("booking", booking_agent.build(model))
    graph.add_node("info", info_agent.build(model))
    graph.add_node("cancel", cancel_agent.build(model))
    graph.add_node("other", decline)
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
        {
            "booking": "booking",
            "info": "info",
            "cancel": "cancel",
            "other": "other",
            "clarify": END,
            "escalate": "escalate",
        },
    )
    for node in ("booking", "info", "cancel", "other", "escalate"):
        graph.add_edge(node, END)
    return cast(SupervisorGraph, graph.compile(checkpointer=checkpointer or MemorySaver()))


def run_turn(
    agent: SupervisorGraph,
    messages: list[dict[str, str]],
    user_text: str,
    *,
    thread_id: str = "cli",
    caller_phone: str | None = None,
) -> tuple[str, list[dict[str, str]]]:
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    turn_input: AgentState = {"messages": [HumanMessage(content=user_text)]}
    # Caller ID fills the number only while we hold none: one the caller spoke is never replaced.
    if caller_phone and not agent.get_state(config).values.get("caller_phone"):
        turn_input["caller_phone"] = caller_phone
    result = agent.invoke(turn_input, config=config)
    reply = "(no response)"
    for msg in reversed(result.get("messages", [])):
        text = message_text(msg.content).strip() if isinstance(msg, AIMessage) else ""
        if text:
            reply = text
            break
    return reply, [
        *messages,
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": reply},
    ]
