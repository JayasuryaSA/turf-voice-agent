from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage

from app.agents import tools
from app.agents.chat import run_turn
from app.agents.subagents.supervisor import build_supervisor


class FakeModel:
    """Deterministic fake model that returns JSON based on the system prompt."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)

    def bind_tools(self, tool_list: list[Any]) -> FakeModel:  # noqa: ANN401
        return self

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
    agent = build_supervisor(model=model)  # MemorySaver default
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


def _book_model(responses: list[dict[str, Any]]) -> FakeModel:
    return FakeModel(
        [
            {
                "when": "You route a caller",
                "reply": {"route": "booking", "confidence": 0.95},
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
    assert state["stage"] == "close"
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
    assert state["clarification_turns"] == 1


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
