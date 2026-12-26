from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage

from app.agents import tools
from app.agents.chat import run_turn
from app.agents.graph import _spoken_summary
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
    # Not recorded in `calls`: the dialogs assert only the booking-changing tool calls.
    monkeypatch.setattr(tools.list_facilities_and_sports, "func", lambda **_: CATALOG)


CATALOG = [
    {
        "slug": "main-ground",
        "name": "Main Ground",
        "sports": [
            {"slug": "cricket", "name": "Cricket"},
            {"slug": "football", "name": "Football"},
        ],
    },
    {"slug": "court-1", "name": "Court 1", "sports": [{"slug": "badminton", "name": "Badminton"}]},
]


class RecordingModel(FakeModel):
    """FakeModel that also keeps every system prompt it was given."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        super().__init__(responses)
        self.systems: list[str] = []

    def invoke(self, messages: list[Any]) -> AIMessage:
        self.systems.append(str(messages[0].content))
        return super().invoke(messages)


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
    # The turn filled five of six details, so it made progress and is not a stalled clarification.
    assert state["clarification_turns"] == 0


def test_questions_use_the_catalog_and_do_not_count_as_clarifications(monkeypatch: Any) -> None:
    """Replays a real test call: book, then two 'what facilities?' questions, then an answer."""
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)

    def understood(text: str) -> dict[str, Any]:
        return {
            "when": "collect booking details",
            "reply": _collect_reply(reply=text, understood=True),
        }

    model = RecordingModel(
        [
            {"when": "You route a caller", "reply": {"route": "booking", "confidence": 0.95}},
            understood("Which facility and sport?"),
            understood("Main Ground: cricket, football. Court 1: badminton."),
            understood("For example, Court 1 for badminton."),
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    reply="Which date?",
                    facility_slug="court-1",
                    sport_slug="badminton",
                    understood=True,
                ),
            },
        ]
    )
    replies, _, state = _run_script(
        model,
        [
            "I want to book a turf",
            "what facilities do you have",
            "give me an example",
            "badminton at court 1",
        ],
    )

    assert replies[3] == "Which date?"
    assert state.get("escalation_reason") is None
    assert state["clarification_turns"] == 0
    # The model is shown the real options and their slugs, so it can list them.
    assert any("Main Ground (main-ground)" in s and "Cricket (cricket)" in s for s in model.systems)


def test_confirm_summary_is_short_and_speakable() -> None:
    details = {
        "facility_slug": "main-ground",
        "sport_slug": "cricket",
        "day": "2030-01-07",
        "start_at": "2030-01-07T19:00:00+05:30",
        "caller_name": "Surya",
        "caller_phone": "6381695683",
    }
    assert _spoken_summary(details) == (
        "Please confirm: cricket at main ground on Monday 7 January at 7 PM, for Surya, "
        "phone 6 3 8 1 6 9 5 6 8 3. Say 'yes book it' to confirm, or tell me what to change."
    )
    assert "7:30 PM" in _spoken_summary({**details, "start_at": "2030-01-07T19:30:00+05:30"})
    # An unparseable time must not crash the turn: fall back to the raw text.
    assert "soon" in _spoken_summary({**details, "start_at": "soon"})


def test_change_at_confirm_is_applied_and_read_back_by_us(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)
    first = {
        "facility_slug": "main-ground",
        "sport_slug": "cricket",
        "day": "2030-01-07",
        "start_at": "2030-01-07T16:25:00+05:30",
        "caller_name": "Surya",
        "caller_phone": "6381695683",
    }
    model = _book_model(
        [
            {"when": "collect booking details", "reply": _collect_reply(**first)},
            {
                "when": "confirm a booking before holding it",
                "reply": {
                    "confirmed": False,
                    "understood": True,
                    # Written by the model; must never be what the caller hears.
                    "reply": "Got it, changing it to 2030-01-07T16:00:00+05:30.",
                    "start_at": "2030-01-07T16:00:00+05:30",
                },
            },
            {
                "when": "confirm a booking before holding it",
                "reply": {"confirmed": True, "reply": "ok"},
            },
        ]
    )
    replies, _, state = _run_script(model, ["book it", "make it 4 PM", "yes"])

    assert "at 4:25 PM" in replies[0]
    assert "at 4 PM" in replies[1] and "2030-01-07T" not in replies[1]
    assert "Say 'yes book it' to confirm" in replies[1]
    held = next(payload for name, payload in calls if name == "hold_slot")
    assert held["start_at"] == "2030-01-07T16:00:00+05:30"
    assert state["hangup"] is True


def test_off_topic_mid_booking_keeps_the_booking_and_does_not_escalate(
    monkeypatch: Any,  # noqa: ANN401
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)
    decline = "I can only help with the turf booking. Which date and time?"
    off_topic = {
        "when": "collect booking details",
        "reply": _collect_reply(reply=decline, understood=True),
    }
    details = {
        "facility_slug": "main-ground",
        "sport_slug": "cricket",
        "day": "2030-01-07",
        "start_at": "2030-01-07T19:00:00+05:30",
        "caller_name": "Surya",
        "caller_phone": "6381695683",
    }
    model = _book_model(
        [
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    reply="Which date?", facility_slug="main-ground", sport_slug="cricket"
                ),
            },
            off_topic,
            off_topic,
            off_topic,
            {"when": "collect booking details", "reply": _collect_reply(**details)},
        ]
    )
    replies, _, state = _run_script(
        model,
        [
            "I want to play cricket",
            "What is Ohm's law?",
            "Tell me a joke",
            "What is the capital of France?",
            "tomorrow 7pm, Surya 6381695683",
        ],
    )

    assert replies[1:4] == [decline] * 3
    assert "Please confirm" in replies[4]  # earlier answers were kept
    assert state.get("escalation_reason") is None


def test_off_topic_at_confirm_is_not_a_failed_turn(monkeypatch: Any) -> None:  # noqa: ANN401
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)
    decline = {
        "when": "confirm a booking before holding it",
        "reply": {
            "confirmed": False,
            "understood": True,
            "reply": "I can only help with the turf booking. Reply yes to confirm.",
        },
    }
    model = _book_model(
        [
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    facility_slug="main-ground",
                    sport_slug="cricket",
                    day="2030-01-07",
                    start_at="2030-01-07T19:00:00+05:30",
                    caller_name="Surya",
                    caller_phone="6381695683",
                ),
            },
            decline,
            decline,
            decline,
            {
                "when": "confirm a booking before holding it",
                "reply": {"confirmed": True, "reply": "ok"},
            },
        ]
    )
    replies, _, state = _run_script(
        model,
        ["book it", "What is Ohm's law?", "Tell me a joke", "Capital of France?", "yes"],
    )

    assert "https://pay.test/link" in replies[4]
    assert state.get("escalation_reason") is None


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


def test_caller_id_fills_the_phone_so_it_is_never_asked(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)
    # The model forgets the phone, as it may: the number must still count as known.
    model = _book_model(
        [
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    facility_slug="main-ground",
                    sport_slug="cricket",
                    day="2030-01-07",
                    start_at="2030-01-07T19:00:00+05:30",
                    caller_name="Surya",
                ),
            }
        ]
    )
    agent = build_supervisor(model=model)
    reply, _ = run_turn(
        agent, [], "cricket at main ground on 7 January 7 PM, I'm Surya",
        thread_id="test", caller_phone="6381695683",
    )
    state = dict(agent.get_state({"configurable": {"thread_id": "test"}}).values)

    assert state["stage"] == "confirm"
    assert state["caller_phone"] == "6381695683"
    assert "6 3 8 1 6 9 5 6 8 3" in reply


def test_a_number_the_caller_speaks_beats_caller_id(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    _stub_tools(monkeypatch, calls)
    known = {"facility_slug": "main-ground", "sport_slug": "cricket", "caller_name": "Surya"}
    model = _book_model(
        [
            # Turn 1: the caller gives another number but no time yet.
            {
                "when": "collect booking details",
                "reply": _collect_reply(**known, caller_phone="9999999999"),
            },
            # Turn 2: the model says nothing about the phone; caller ID must not come back.
            {
                "when": "collect booking details",
                "reply": _collect_reply(
                    **known, day="2030-01-07", start_at="2030-01-07T19:00:00+05:30"
                ),
            },
        ]
    )
    agent = build_supervisor(model=model)
    messages: list[dict[str, str]] = []
    for text in ("cricket at main ground, I'm Surya, use 9999999999", "7 January at 7 PM"):
        _, messages = run_turn(agent, messages, text, thread_id="test", caller_phone="6381695683")
    state = dict(agent.get_state({"configurable": {"thread_id": "test"}}).values)

    assert state["caller_phone"] == "9999999999"

