from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage

from app.agents import tools
from app.agents.chat import run_turn
from app.agents.graph import build_graph


class FakeModel:
    """Deterministic fake model that returns JSON based on the system prompt."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)

    def invoke(self, messages: list[Any]) -> AIMessage:
        system = messages[0].content if messages else ""
        for i, item in enumerate(self._responses):
            if item["when"] in system:
                self._responses.pop(i)
                return AIMessage(content=json.dumps(item["reply"]))
        raise AssertionError(f"Unexpected prompt: {system[:120]}")


def _run_script(
    model: FakeModel, turns: list[str]
) -> tuple[list[str], list[dict[str, str]], dict[str, Any]]:
    agent = build_graph(model=model)  # MemorySaver default
    messages: list[dict[str, str]] = []
    replies: list[str] = []
    for text in turns:
        reply, messages = run_turn(agent, messages, text, thread_id="test")
        replies.append(reply)
    state = dict(agent.get_state({"configurable": {"thread_id": "test"}}).values)
    return replies, messages, state


def _stub_tools(monkeypatch: Any, calls: list[tuple[str, dict[str, Any]]]) -> None:
    def fake(name: str, result: dict[str, Any] | list[Any]) -> Any:  # noqa: ANN401
        def run(**payload: Any) -> dict[str, Any] | list[Any]:  # noqa: ANN401
            calls.append((name, payload))
            return result

        return run

    monkeypatch.setattr(
        tools.check_availability,
        "func",
        fake("check_availability", {"sport": {"facility_sport_id": 11}, "slots": []}),
    )
    monkeypatch.setattr(
        tools.hold_slot, "func", fake("hold_slot", {"id": "booking-1", "status": "held"})
    )
    monkeypatch.setattr(
        tools.send_payment_link,
        "func",
        fake("send_payment_link", {"short_url": "https://pay.test/link"}),
    )
    monkeypatch.setattr(
        tools.get_booking, "func", fake("get_booking", [{"id": "b-1", "status": "confirmed"}])
    )
    monkeypatch.setattr(
        tools.request_cancellation,
        "func",
        fake("request_cancellation", {"id": "r-1", "status": "pending_admin"}),
    )
    monkeypatch.setattr(
        tools.list_facilities_and_sports,
        "func",
        fake(
            "list_facilities_and_sports", [{"name": "Main Ground", "sports": [{"name": "Cricket"}]}]
        ),
    )
    monkeypatch.setattr(
        tools.search_turf_info, "func", fake("search_turf_info", {"status": "not_indexed"})
    )
    monkeypatch.setattr(tools.escalate_to_human, "func", fake("escalate_to_human", {"id": "e-1"}))


def _book_model(responses: list[dict[str, Any]]) -> FakeModel:
    return FakeModel(
        [
            {
                "when": "classify the user's latest message",
                "reply": {"intent": "book", "reply": "Sure"},
            },
            *responses,
        ]
    )


def _collect_reply(**fields: Any) -> dict[str, Any]:  # noqa: ANN401
    base: dict[str, Any] = {
        "reply": "ok",
        "facility_slug": None,
        "sport_slug": None,
        "day": None,
        "start_at": None,
        "caller_name": None,
        "caller_phone": None,
    }
    base.update(fields)
    return base


def test_dialog_1_booking_holds_and_sends_payment(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)

    model = _book_model(
        [
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    reply="What date do you want?",
                    facility_slug="main-ground",
                    sport_slug="cricket",
                    caller_name="Surya",
                    caller_phone="6381695683",
                ),
            },
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    facility_slug="main-ground",
                    sport_slug="cricket",
                    day="2030-01-07",
                    start_at="2030-01-07T16:00:00+05:30",
                    caller_name="Surya",
                    caller_phone="6381695683",
                ),
            },
            {
                "when": "confirm a booking before holding it",
                "reply": {"confirmed": True, "reply": "ok"},
            },
        ]
    )
    replies, _, state = _run_script(
        model,
        [
            "book cricket at main ground 4-5pm, my name is surya 6381695683",
            "2030-01-07",
            "yes",
        ],
    )
    assert "What date do you want?" in replies[0]
    assert "Please confirm" in replies[1]
    assert "https://pay.test/link" in replies[2]
    assert "Goodbye" in replies[2]
    assert state["hangup"] is True
    assert state["done"] is True
    assert state["booking_id"] == "booking-1"
    assert [c[0] for c in calls] == ["check_availability", "hold_slot", "send_payment_link"]


def test_dialog_2_missing_date_does_not_hold(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)

    model = _book_model(
        [
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    reply="What date do you want to book?",
                    facility_slug="main-ground",
                    sport_slug="cricket",
                    start_at="2030-01-07T16:00:00+05:30",
                    caller_name="Surya",
                    caller_phone="6381695683",
                ),
            }
        ]
    )
    replies, _, state = _run_script(model, ["book cricket 4-5pm my name surya 6381695683"])
    assert "date" in replies[0].lower()
    assert calls == []


def test_dialog_3_confirm_decline_then_yes(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)

    model = _book_model(
        [
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    facility_slug="main-ground",
                    sport_slug="cricket",
                    day="2030-01-07",
                    start_at="2030-01-07T16:00:00+05:30",
                    caller_name="Surya",
                    caller_phone="6381695683",
                ),
            },
            {
                "when": "confirm a booking before holding it",
                "reply": {"confirmed": False, "reply": "Please confirm."},
            },
            {
                "when": "confirm a booking before holding it",
                "reply": {"confirmed": True, "reply": "ok"},
            },
        ]
    )
    replies, _, state = _run_script(
        model,
        ["book cricket main ground 2030-01-07 4-5pm surya 6381695683", "not sure", "yes"],
    )
    assert "Please confirm" in replies[0]
    assert "Please confirm." in replies[1]
    assert "https://pay.test/link" in replies[2]
    assert state["hangup"] is True
    assert [c[0] for c in calls] == ["check_availability", "hold_slot", "send_payment_link"]


def test_dialog_4_cancel_by_phone_requests_cancellation(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)

    model = FakeModel(
        [
            {
                "when": "classify the user's latest message",
                "reply": {"intent": "cancel", "reply": "ok"},
            },
            {
                "when": "help cancel an existing confirmed booking",
                "reply": {
                    "reply": "What's the reason?",
                    "caller_phone": "6381695683",
                    "reason": None,
                    "ready": False,
                },
            },
            {
                "when": "help cancel an existing confirmed booking",
                "reply": {
                    "reply": "ok",
                    "caller_phone": "6381695683",
                    "reason": "plans changed",
                    "ready": True,
                },
            },
        ]
    )
    replies, _, state = _run_script(model, ["cancel my booking", "6381695683, plans changed"])
    assert "reason" in replies[0].lower()
    assert "Cancellation requested" in replies[1]
    assert not state.get("hangup")
    assert calls[0][0] == "get_booking"
    assert calls[1] == ("request_cancellation", {"booking_id": "b-1", "reason": "plans changed"})


def test_dialog_5_cancel_by_booking_id(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)

    model = FakeModel(
        [
            {
                "when": "classify the user's latest message",
                "reply": {"intent": "cancel", "reply": "ok"},
            },
            {
                "when": "help cancel an existing confirmed booking",
                "reply": {
                    "reply": "ok",
                    "booking_id": "b-1",
                    "reason": "rain",
                    "ready": True,
                },
            },
        ]
    )
    replies, _, state = _run_script(model, ["cancel booking b-1 because of rain"])
    assert "Cancellation requested" in replies[0]
    assert calls == [("request_cancellation", {"booking_id": "b-1", "reason": "rain"})]


def test_info_and_escalation_flows(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)

    info = FakeModel(
        [{"when": "classify the user's latest message", "reply": {"intent": "info", "reply": "ok"}}]
    )
    replies, _, state = _run_script(info, ["what facilities are available?"])
    assert "Main Ground" in replies[0] and "Cricket" in replies[0]

    escalate = FakeModel(
        [
            {
                "when": "classify the user's latest message",
                "reply": {"intent": "escalate", "reply": "ok"},
            }
        ]
    )
    replies, _, state = _run_script(escalate, ["talk to human"])
    assert "notified the admin" in replies[0].lower()
    assert any(c[0] == "escalate_to_human" for c in calls)
