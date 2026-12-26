from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.tools import ToolException

from app.agents import tools
from app.agents.subagents import booking_agent, cancel_agent, info_agent
from app.agents.subagents.escalation_policy import HUMAN_REPLY, wants_human
from app.agents.subagents.supervisor import (
    CLARIFY_REPLY,
    OUT_OF_SCOPE_REPLY,
    build_supervisor,
    run_turn,
)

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
    # Not recorded in `calls`: booking tests assert only the booking-changing tool calls.
    monkeypatch.setattr(tools.list_facilities_and_sports, "func", lambda **_: [])
    monkeypatch.setattr(tools.escalate_to_human, "func", escalate_run)


def test_scoped_tool_lists() -> None:
    assert {t.name for t in booking_agent.TOOLS} == {
        "list_facilities_and_sports",
        "check_availability",
        "hold_slot",
        "send_payment_link",
        "escalate_to_human",
    }
    assert {t.name for t in info_agent.TOOLS} == {
        "search_turf_info",
        "list_facilities_and_sports",
        "escalate_to_human",
    }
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


def test_info_route_answers_sports_from_the_live_list(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    listed: list[str] = []

    def catalog(**_: Any) -> list[dict[str, Any]]:  # noqa: ANN401
        listed.append("called")
        return [{"slug": "main-ground", "name": "Main Ground", "sports": [{"slug": "cricket"}]}]

    monkeypatch.setattr(tools.list_facilities_and_sports, "func", catalog)
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "info", "confidence": 0.95}')],
            INFO: [
                AIMessage(
                    content="",
                    tool_calls=[_call("list_facilities_and_sports", {}, "c1")],
                ),
                AIMessage(content="We offer cricket at the Main Ground."),
            ],
        }
    )
    reply, _ = run_turn(build_supervisor(model=model), [], "Which sports do you have?")

    # The sports and facilities live in the database, not in an uploaded document.
    assert listed == ["called"]
    assert reply == "We offer cricket at the Main Ground."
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


def test_unclear_message_is_asked_again_not_escalated(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel(
        {
            ROUTER: [
                AIMessage(content='{"route": "info", "confidence": 0.3}'),  # "hello"
                AIMessage(content='{"route": "info", "confidence": 0.9}'),
            ],
            INFO: [AIMessage(content="We have a main ground and Court 1.")],
        }
    )
    agent = build_supervisor(model=model)
    reply, messages = run_turn(agent, [], "हेलो!")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    # A greeting or a garbled line is not an emergency: say what we can do and keep the call.
    assert reply == CLARIFY_REPLY
    assert escalations == []
    assert state["clarification_turns"] == 1
    assert not state.get("done")

    reply, _ = run_turn(agent, messages, "What facilities do you have?")
    assert reply == "We have a main ground and Court 1."
    assert escalations == []


def test_greeting_gets_a_friendly_reply_and_never_counts_as_unclear(
    monkeypatch: Any,  # noqa: ANN401
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    greeting = AIMessage(content='{"route": "greeting", "confidence": 0.9}')
    agent = build_supervisor(model=FakeModel({ROUTER: [greeting, greeting, greeting]}))
    messages: list[dict[str, str]] = []
    replies = []
    for text in ("Hello", "hi", "namaste"):
        reply, messages = run_turn(agent, messages, text)
        replies.append(reply)
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert replies == [CLARIFY_REPLY] * 3
    assert state["clarification_turns"] == 0
    assert escalations == []


def test_reply_given_as_text_blocks_is_still_spoken(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    # Gemini often returns the answer as a list of blocks, not a plain string.
    blocks: list[str | dict[str, Any]] = [{"type": "text", "text": "We have a main ground."}]
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "info", "confidence": 0.9}')],
            INFO: [AIMessage(content=blocks)],
        }
    )
    reply, _ = run_turn(build_supervisor(model=model), [], "What facilities do you have?")

    assert reply == "We have a main ground."


def test_third_unclear_message_in_a_row_escalates(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    unclear = AIMessage(content='{"route": "booking", "confidence": 0.2}')
    agent = build_supervisor(model=FakeModel({ROUTER: [unclear, unclear]}))
    messages: list[dict[str, str]] = []
    replies = []
    for text in ("uhh", "mmm", "hmm"):
        reply, messages = run_turn(agent, messages, text)
        replies.append(reply)

    assert replies == [CLARIFY_REPLY, CLARIFY_REPLY, HUMAN_REPLY]
    assert [e["reason"] for e in escalations] == ["repeated_clarification"]
    assert calls == []


def test_off_topic_question_is_declined_not_escalated(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel(
        {
            ROUTER: [
                AIMessage(content='{"route": "other", "confidence": 0.95}'),
                AIMessage(content='{"route": "info", "confidence": 0.9}'),
            ],
            INFO: [AIMessage(content="We have a main ground and Court 1.")],
        }
    )
    agent = build_supervisor(model=model)
    reply, messages = run_turn(agent, [], "What is Ohm's law?")

    assert reply == OUT_OF_SCOPE_REPLY
    assert escalations == []
    assert calls == []

    # The next on-topic question is handled normally; nothing sticks from the decline.
    reply, _ = run_turn(agent, messages, "What facilities do you have?")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)
    assert reply == "We have a main ground and Court 1."
    assert state["route"] == "info"
    assert escalations == []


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


def test_escalation_does_not_stick_to_later_turns(monkeypatch: Any) -> None:  # noqa: ANN401
    """The reason is checkpointed, so a later normal turn must not re-escalate."""
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "info", "confidence": 0.9}')],
            INFO: [AIMessage(content="We have a main ground and Court 1.")],
        }
    )
    agent = build_supervisor(model=model)
    reply, messages = run_turn(agent, [], "I want to talk to a human")
    assert reply == HUMAN_REPLY

    reply, _ = run_turn(agent, messages, "What facilities do you have?")
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert reply == "We have a main ground and Court 1."
    assert state["route"] == "info"
    assert state["escalation_reason"] is None
    assert len(escalations) == 1


def test_booking_progress_does_not_count_as_clarification(monkeypatch: Any) -> None:  # noqa: ANN401
    """A caller who gives one new detail per turn is cooperating, not stalling."""
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    empty: dict[str, Any] = dict.fromkeys(
        ("facility_slug", "sport_slug", "day", "start_at", "caller_name", "caller_phone")
    )
    steps = [
        {"facility_slug": "main-ground", "sport_slug": "cricket"},
        {"day": "2030-01-07", "start_at": "2030-01-07T19:00:00+05:30"},
        {"caller_name": "Surya"},
        {"caller_phone": "6381695683"},
    ]
    known: dict[str, Any] = {}
    scripts: list[AIMessage] = []
    for step in steps:
        known |= step
        scripts.append(AIMessage(content=json.dumps({**empty, **known, "reply": "What else?"})))
    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "booking", "confidence": 0.9}')],
            BOOKING: scripts,
        }
    )
    agent = build_supervisor(model=model)
    messages: list[dict[str, str]] = []
    for text in ("book cricket", "tomorrow 7pm", "my name is Surya", "6381695683"):
        reply, messages = run_turn(agent, messages, text)
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert "Please confirm" in reply
    assert state["escalation_reason"] is None
    assert escalations == []


def test_answers_from_tools_do_not_count_as_clarifications(monkeypatch: Any) -> None:  # noqa: ANN401
    """A turn answered from a tool result is progress; only tool-less replies are clarifications."""
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)

    def search(call_id: str) -> AIMessage:
        return AIMessage(
            content="",
            tool_calls=[_call("search_turf_info", {"query": "facilities"}, call_id)],
        )

    model = FakeModel(
        {
            ROUTER: [AIMessage(content='{"route": "info", "confidence": 0.9}') for _ in range(3)],
            INFO: [
                search("c1"),
                AIMessage(content="Main ground and Court 1."),
                AIMessage(content="Sorry, could you say that again?"),
                search("c2"),
                AIMessage(content="Court 1 is for badminton."),
            ],
        }
    )
    agent = build_supervisor(model=model)
    messages: list[dict[str, str]] = []
    for text in ("What facilities do you have?", "hmm what", "Which court is for badminton?"):
        reply, messages = run_turn(agent, messages, text)
    state = dict(agent.get_state({"configurable": {"thread_id": "cli"}}).values)

    assert reply == "Court 1 is for badminton."
    assert state["escalation_reason"] is None
    assert escalations == []


def test_escalation_carries_the_callers_number(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    escalations: list[dict[str, Any]] = []
    _stub_tools(monkeypatch, calls, escalations=escalations)
    agent = build_supervisor(model=FakeModel({}))
    run_turn(agent, [], "I want to talk to a human", caller_phone="6381695683")

    # Without it the admin's card says "Caller: unknown" and nobody knows who to ring back.
    assert escalations[0]["caller_phone"] == "6381695683"

