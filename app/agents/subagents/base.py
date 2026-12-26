"""Shared LangGraph plumbing for scoped subagents."""

from __future__ import annotations

import json
from typing import Any, cast

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, ToolException
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolInvocationError

from app.agents.state import AgentState
from app.agents.subagents.escalation_policy import (
    HUMAN_REPLY,
    escalate,
    escalation_reason,
    is_non_recoverable,
)
from app.core.config import settings

Subgraph = CompiledStateGraph[AgentState, None, AgentState, AgentState]


def default_model(model: Any | None = None) -> Any:  # noqa: ANN401
    return model or ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key.get_secret_value(),
        temperature=0,
    )


def last_user_text(messages: list[AnyMessage]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


def _used_tools_this_turn(messages: list[AnyMessage]) -> bool:
    """True if a tool already ran since the caller's latest message."""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            return False
        if isinstance(msg, ToolMessage):
            return True
    return False


def message_text(content: Any) -> str:  # noqa: ANN401
    """A model's text, whether it came back as a plain string or as a list of text blocks."""
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content if isinstance(content, str) else ""


def llm_json(model: Any, system: str, messages: list[AnyMessage]) -> dict[str, Any]:  # noqa: ANN401
    response = model.invoke([SystemMessage(content=system), *messages])
    text = message_text(response.content).strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _tool_node(tool_list: list[BaseTool]) -> Any:  # noqa: ANN401
    node = ToolNode(tool_list, handle_tool_errors=False)

    def run(state: AgentState) -> dict[str, Any]:
        try:
            result: dict[str, Any] = node.invoke(state)
            return result
        except (ToolInvocationError, ToolException) as exc:
            escalate("tool_execution_error", str(exc)[:300])
            return {
                "messages": [AIMessage(content=HUMAN_REPLY)],
                "escalation_reason": "tool_execution_error",
                "done": True,
                "clarification_turns": 0,
            }

    return run


def build_subagent(
    tool_list: list[BaseTool], system: str, model: Any | None = None
) -> Subgraph:  # noqa: ANN401
    llm = default_model(model).bind_tools(tool_list)

    def agent(state: AgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        prior = int(state.get("clarification_turns", 0))
        reason = escalation_reason(text=last_user_text(messages), prior_clarifications=prior)
        if reason:
            return {"escalation_reason": reason}
        response = llm.invoke([SystemMessage(content=system), *messages])
        if getattr(response, "tool_calls", None) or _used_tools_this_turn(messages):
            # Calling a tool, or answering from tool results, is progress, not a clarification.
            return {"messages": [response], "clarification_turns": 0, "needs_clarification": False}
        return {
            "messages": [response],
            "clarification_turns": prior + 1,
            "needs_clarification": True,
        }

    def after_agent(state: AgentState) -> str:
        if state.get("escalation_reason"):
            return "escalate"
        messages = state.get("messages", [])
        last = messages[-1] if messages else None
        if isinstance(last, AIMessage) and last.tool_calls:
            return "tools"
        return "end"

    def after_tools(state: AgentState) -> str:
        if state.get("escalation_reason"):
            return "end"
        for msg in reversed(state.get("messages", [])):
            if isinstance(msg, ToolMessage) and is_non_recoverable(msg):
                return "escalate"
        return "agent"

    def escalated(state: AgentState) -> dict[str, Any]:
        reason = str(state.get("escalation_reason") or "tool_execution_error")
        escalate(reason, last_user_text(state.get("messages", [])), state.get("caller_phone"))
        return {
            "messages": [AIMessage(content=HUMAN_REPLY)],
            "done": True,
            "clarification_turns": 0,
        }

    graph: Any = StateGraph(AgentState)
    graph.add_node("agent", agent)
    graph.add_node("tools", _tool_node(tool_list))
    graph.add_node("escalate", escalated)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges(
        "agent", after_agent, {"tools": "tools", "escalate": "escalate", "end": END}
    )
    graph.add_conditional_edges(
        "tools", after_tools, {"agent": "agent", "escalate": "escalate", "end": END}
    )
    graph.add_edge("escalate", END)
    return cast(Subgraph, graph.compile())
