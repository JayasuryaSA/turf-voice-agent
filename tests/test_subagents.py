from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.tools import ToolException

from app.agents import tools
from app.agents.subagents import booking_agent, cancel_agent, info_agent
from app.agents.subagents.escalation_policy import HUMAN_REPLY, wants_human
from app.agents.subagents.supervisor import build_supervisor, run_turn

ROUTER = "You route a caller"
BOOKING = ("You collect booking details", "confirm a booking before holding it")
INFO = "You answer turf rules"
CANCEL = "You handle cancellation"


class FakeModel:
    """Returns scripted responses based on which subagent's system prompt it sees."""

    def __init__(self, scripts: dict[str | tuple[str, ...], list[Any]]) -> None:
        self.scripts = {key: list(values) for key, values in scripts.items()}

    def bind_tools(self, tool_list: list[Any]) -> FakeModel:  # noqa: ANN401
        return self

    def invoke(self, messages: list[Any]) -> Any:  # noqa: ANN401
        system = messages[0].content if isinstance(messages[0], SystemMessage) else ""
        key = next(
            (
                k
                for k in self.scripts
                if (any(p in str(system) for p in k) if isinstance(k, tuple) else k in str(system))
            ),
            "",
        )
        return self.scripts[key].pop(0)


def _call(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def _stub_tools(
    monkeypatch: Any,  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]],
    *,
    escalations: list[dict[str, Any]],
    bookings: list[dict[str, Any]] | None = None,
) -> None:
    def fake(name: str, result: Any) -> Any:  # noqa: ANN401
        def run(**payload: Any) -> Any:  # noqa: ANN401
            calls.append((name, payload))
            return result

        return run

    def escalate_run(**payload: Any) -> dict[str, Any]:  # noqa: ANN401
        escalations.append(payload)
        return {"id": "esc-1"}

    monkeypatch.setattr(
        tools.check_availability,
        "func",
        fake("check_availability", {"sport": {"facility_sport_id": 11}, "slots": []}),
    )
    monkeypatch.setattr(tools.hold_slot, "func", fake("hold_slot", {"id": "booking-1"}))
    monkeypatch.setattr(
        tools.send_payment_link,
        "func",
        fake("send_payment_link", {"short_url": "https://pay.test/link"}),
    )
    monkeypatch.setattr(
        tools.get_booking,
        "func",
        fake("get_booking", bookings or [{"id": "booking-1", "status": "confirmed"}]),
    )
    monkeypatch.setattr(
        tools.request_cancellation, "func", fake("request_cancellation", {"status": "requested"})
    )
    monkeypatch.setattr(
        tools.search_turf_info,
        "func",
        fake("search_turf_info", {"status": "not_indexed", "message": "KB not wired yet"}),
    )
    monkeypatch.setattr(
        tools.list_facilities_and_sports, "func", fake("list_facilities_and_sports", [])
    )
    monkeypatch.setattr(tools.escalate_to_human, "func", escalate_run)


def test_scoped_tool_lists() -> None:
    assert {t.name for t in booking_agent.TOOLS} == {
        "list_facilities_and_sports",
        "check_availability",
        "hold_slot",
        "send_payment_link",
        "escalate_to_human",
    }
    assert {t.name for t in info_agent.TOOLS} == {"search_turf_info", "escalate_to_human"}
    assert {t.name for t in cancel_agent.TOOLS} == {
        "get_booking",
        "request_cancellation",
        "escalate_to_human",
    }


def test_info_route_uses_rag_stub(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "info", "confidence": 0.93}')],
            INFO: [
                AIMessage(
                    content="",
                    tool_calls=[
                        _call(
                            "search_turf_info",
                            {"query": "sports and cricket price"},
                            "c1",
                        )
                    ]
                ),
                AIMessage(content="Cricket pricing is in the knowledge base (stub)."),
            ],
        }
    )
    agent = build_supervisor(model=model)
    replies, _ = run_turn(agent, [], "What sports do you have and how much is cricket?")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert state["route"] == "info"
    assert [name for name, _ in calls] == ["search_turf_info"]
    assert "Cricket" in replies
    assert escalations == []


def test_booking_route_holds_slot_and_hangs_up(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    details = {
        "facility_slug": "main-ground",
        "sport_slug": "football",
        "day": "2030-01-07",
        "start_at": "2030-01-07T19:00:00+05:30",
        "caller_name": "Surya",
        "caller_phone": "6381695683",
        "reply": "ok",
    }
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "booking", "confidence": 0.97}')],
            BOOKING: [
                AIMessage(content=json.dumps(details)),
                AIMessage(content='{"confirmed": true, "reply": "ok"}'),
            ],
        }
    )
    agent = build_supervisor(model=model)
    messages: list[dict[str, str]] = []
    replies, messages = run_turn(agent, messages, "Book football 7pm tomorrow, Surya 6381695683")
    assert "Please confirm" in replies
    replies, _ = run_turn(agent, messages, "yes")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert state["route"] == "booking"
    assert [name for name, _ in calls] == [
        "check_availability",
        "hold_slot",
        "send_payment_link",
    ]
    assert state["hangup"] is True
    assert "Goodbye" in replies
    assert escalations == []


def test_cancel_route_requests_cancellation(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "cancel", "confidence": 0.91}')],
            CANCEL: [
                AIMessage(
                    content="",
                    tool_calls=[_call("get_booking", {"booking_id_or_phone": "6381695683"}, "c1")],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        _call(
                            "request_cancellation",
                            {"booking_id": "booking-1", "reason": "plans changed"},
                            "c2",
                        )
                    ]
                ),
                AIMessage(content="Cancellation requested. Refund after admin approval."),
            ],
        }
    )
    agent = build_supervisor(model=model)
    replies, _ = run_turn(agent, [], "Cancel my booking 6381695683, plans changed")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert state["route"] == "cancel"
    assert [name for name, _ in calls] == ["get_booking", "request_cancellation"]
    assert calls[1][1]["booking_id"] == "booking-1"
    assert "admin approval" in replies


def test_cancel_by_phone_collects_reason(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel(
        {
            ROUTER: [
                AIMessage(content='{"route": "cancel", "confidence": 0.9}'),
                AIMessage(content='{"route": "cancel", "confidence": 0.9}'),
            ],
            CANCEL: [
                AIMessage(
                    content="",
                    tool_calls=[_call("get_booking", {"booking_id_or_phone": "6381695683"}, "c1")],
                ),
                AIMessage(content="What's the reason?"),
                AIMessage(
                    content="",
                    tool_calls=[
                        _call(
                            "request_cancellation",
                            {"booking_id": "booking-1", "reason": "plans changed"},
                            "c2",
                        )
                    ],
                ),
                AIMessage(content="Cancellation requested."),
            ],
        }
    )
    agent = build_supervisor(model=model)
    messages: list[dict[str, str]] = []
    replies, messages = run_turn(agent, messages, "cancel my booking")
    assert "reason" in replies.lower()
    replies, _ = run_turn(agent, messages, "6381695683, plans changed")
    assert "Cancellation requested" in replies
    assert calls[0][0] == "get_booking"
    assert calls[1] == (
        "request_cancellation",
        {"booking_id": "booking-1", "reason": "plans changed"},
    )


def test_cancel_agent_clarifies_multiple_active_bookings(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(
        monkeypatch,
        calls,
        escalations=escalations,
        bookings=[{"id": "b-1"}, {"id": "b-2"}],
    )
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "cancel", "confidence": 0.9}')],
            CANCEL: [
                AIMessage(
                    content="",
                    tool_calls=[_call("get_booking", {"booking_id_or_phone": "6381695683"}, "c1")],
                ),
                AIMessage(content="You have two active bookings. Which one should I cancel?"),
            ],
        }
    )
    agent = build_supervisor(model=model)
    replies, _ = run_turn(agent, [], "Cancel my booking")
    assert "two active bookings" in replies
    assert [name for name, _ in calls] == ["get_booking"]


def test_human_request_escalates_with_summary(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel({})
    agent = build_supervisor(model=model)
    replies, _ = run_turn(agent, [], "I want to talk to a human")

    assert wants_human("I want to talk to a human")
    assert len(escalations) == 1
    assert escalations[0]["reason"] == "user_requested"
    assert "talk to a human" in escalations[0]["summary"]
    assert replies == HUMAN_REPLY
    assert calls == []


def test_low_confidence_escalates_directly(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel({ROUTER: [AIMessage(content='{"route": "booking", "confidence": 0.4}')]})
    agent = build_supervisor(model=model)
    replies, _ = run_turn(agent, [], "uhh maybe something?")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert state["route"] == "escalate"
    assert escalations[0]["reason"] == "low_confidence"
    assert replies == HUMAN_REPLY
    assert calls == []


def test_three_clarifications_auto_escalate(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    clarification = json.dumps(
        {
            "reply": "Sorry, I didn't catch that. What date?",
            "facility_slug": None,
            "sport_slug": None,
            "day": None,
            "start_at": None,
            "caller_name": None,
            "caller_phone": None,
        }
    )
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "booking", "confidence": 0.8}')],
            BOOKING: [AIMessage(content=clarification), AIMessage(content=clarification)],
        }
    )
    agent = build_supervisor(model=model)
    messages: list[dict[str, str]] = []
    for _ in range(3):
        reply, messages = run_turn(agent, messages, "sorry, I didn't catch that")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert state["route"] == "escalate"
    assert state["escalation_reason"] == "repeated_clarification"
    assert len(escalations) == 1
    assert escalations[0]["reason"] == "repeated_clarification"
    assert reply == HUMAN_REPLY


def test_non_recoverable_tool_error_auto_escalates(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)

    def boom(**_: Any) -> dict[str, Any]:  # noqa: ANN401
        raise ToolException("KB backend unavailable")

    monkeypatch.setattr(tools.search_turf_info, "func", boom)
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "info", "confidence": 0.9}')],
            INFO: [
                AIMessage(
                    content="",
                    tool_calls=[_call("search_turf_info", {"query": "rules"}, "c1")]
                )
            ],
        }
    )
    agent = build_supervisor(model=model)
    reply, _ = run_turn(agent, [], "What are the rules?")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert state["escalation_reason"] == "tool_execution_error"
    assert escalations[0]["reason"] == "tool_execution_error"
    assert reply == HUMAN_REPLY
