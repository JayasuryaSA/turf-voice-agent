"""Day 13-14: LiveKit voice worker wiring, agent settings and cached TTS previews."""

from __future__ import annotations

import asyncio
import io
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jose import jwt
from livekit.agents import AgentServer, ModelSettings, llm
from livekit.agents.types import NOT_GIVEN, FlushSentinel
from livekit.plugins import google
from pydantic import ValidationError

from app.api.v1 import agent as agent_brain
from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.schemas.agent_config import VOICE_IDS, AgentSettingsUpdate
from app.services import voice_preview
from app.voice.agent import (
    ENGLISH_FILLERS,
    FALLBACK,
    HINDI_FILLERS,
    BrainAgent,
    BrainPlaceholderLLM,
    last_user_text,
)
from app.voice.worker import (
    WorkerSettings,
    build_stt,
    caller_language,
    entrypoint,
    fetch_agent_settings,
    fetch_stt_hints,
    server,
    stt_languages,
)
from scripts.livekit_cli_join import build_join_token
from tests.conftest import TEST_ADMIN_EMAIL, TEST_AGENT_KEY, TEST_LIVEKIT_API_KEY

client = TestClient(app)


def test_join_token_has_room_grant() -> None:
    token = build_join_token("turf-echo", "cli-check")
    claims = jwt.decode(token, key="", options={"verify_signature": False})
    assert claims["iss"] == TEST_LIVEKIT_API_KEY
    assert claims["sub"] == "cli-check"
    assert claims["video"]["roomJoin"] is True
    assert claims["video"]["room"] == "turf-echo"


def test_worker_registers_stt_entrypoint() -> None:
    assert isinstance(server, AgentServer)
    assert callable(entrypoint)


def _captured_stt(
    monkeypatch: pytest.MonkeyPatch,
    *args: Any,  # noqa: ANN401
    mixed: bool = True,
    credentials: str = "",
) -> dict[str, object]:
    captured: dict[str, object] = {}

    class FakeSTT:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(google, "STT", FakeSTT)
    monkeypatch.setattr(settings, "google_stt_mixed_language", mixed)
    monkeypatch.setattr(settings, "google_application_credentials", credentials)
    build_stt(*args)
    return captured


def test_build_stt_follows_admin_language_and_hears_mixed_speech(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # English only for now: Hindi isn't a Google STT alternate.
    assert _captured_stt(monkeypatch, "hi-IN")["languages"] == ["hi-IN"]
    assert _captured_stt(monkeypatch, "en-IN")["languages"] == ["en-IN"]
    assert _captured_stt(monkeypatch, "en-US")["languages"] == ["en-US"]


def test_build_stt_mixed_language_can_be_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _captured_stt(monkeypatch, "en-IN", mixed=False)["languages"] == ["en-IN"]


def test_build_stt_boosts_hints_and_passes_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _captured_stt(monkeypatch, "en-IN", ["Cricket", "play Cricket"])
    assert captured["keywords"] == [("Cricket", 10.0), ("play Cricket", 10.0)]
    assert captured["credentials_file"] == NOT_GIVEN

    assert _captured_stt(monkeypatch, "en-IN")["keywords"] == NOT_GIVEN
    assert (
        _captured_stt(monkeypatch, "en-IN", credentials="C:/tmp/sa.json")["credentials_file"]
        == "C:/tmp/sa.json"
    )


def _fake_facilities_client(payload: object, captured: dict[str, Any]) -> type:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return payload

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            return None

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str) -> FakeResponse:
            captured["url"] = url
            return FakeResponse()

    return FakeClient


def test_fetch_stt_hints_lists_facilities_and_sports(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    facilities = [
        {"name": "Main Ground", "sports": [{"name": "Cricket"}, {"name": "Football"}]},
        {"name": "Court 1", "sports": [{"name": "Badminton"}, {"name": "Cricket"}]},
    ]
    monkeypatch.setattr(
        "app.voice.worker.httpx.AsyncClient", _fake_facilities_client(facilities, captured)
    )

    assert asyncio.run(fetch_stt_hints()) == [
        "Main Ground",
        "Cricket",
        "play Cricket",
        "Football",
        "play Football",
        "Court 1",
        "Badminton",
        "play Badminton",
    ]
    assert captured["url"] == f"{settings.app_base_url}/facilities"


def test_fetch_stt_hints_is_empty_when_api_fails_or_is_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class DownClient:
        def __init__(self, **kwargs: object) -> None:
            return None

        async def __aenter__(self) -> DownClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str) -> Any:  # noqa: ANN401
            raise httpx.ConnectError("api down")

    monkeypatch.setattr("app.voice.worker.httpx.AsyncClient", DownClient)
    assert asyncio.run(fetch_stt_hints()) == []

    monkeypatch.setattr(
        "app.voice.worker.httpx.AsyncClient", _fake_facilities_client({"oops": 1}, {})
    )
    assert asyncio.run(fetch_stt_hints()) == []


def test_fetch_agent_settings_reads_over_http(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {
                "voice_id": "Kore",
                "language": "en-IN",
                "greeting_override": "Namaste!",
                "updated_at": "2026-12-25T00:00:00Z",
            }

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            captured["kwargs"] = kwargs

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str, *, headers: dict[str, str]) -> FakeResponse:
            captured["url"] = url
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setattr("app.voice.worker.httpx.AsyncClient", FakeClient)
    cfg = asyncio.run(fetch_agent_settings())
    assert cfg == WorkerSettings("Kore", "en-IN", "Namaste!")
    assert captured["url"] == f"{settings.app_base_url}/agent/settings"
    assert captured["headers"] == {"X-Agent-Key": TEST_AGENT_KEY}


def test_fetch_agent_settings_falls_back_on_bad_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {"voice_id": "NotAGeminiVoice", "language": "en-IN", "greeting_override": None}

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str, *, headers: dict[str, str]) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr("app.voice.worker.httpx.AsyncClient", FakeClient)
    assert asyncio.run(fetch_agent_settings()) == WorkerSettings()


def test_settings_schema_allowlist() -> None:
    assert len(VOICE_IDS) >= 8
    assert AgentSettingsUpdate(voice_id="Kore", language="hi-IN").voice_id == "Kore"
    with pytest.raises(ValidationError):
        AgentSettingsUpdate(voice_id="NotAGeminiVoice")
    with pytest.raises(ValidationError):
        AgentSettingsUpdate(greeting_override="x" * 501)


def test_admin_settings_and_voice_routes_require_auth() -> None:
    assert client.get("/admin/settings").status_code == 401
    assert client.get("/agent/settings").status_code == 401
    token = create_access_token(subject=TEST_ADMIN_EMAIL)
    headers = {"Authorization": f"Bearer {token}"}
    assert (
        client.post(
            "/admin/voice/preview",
            json={"voice_id": "NotAGeminiVoice", "text": "Hello"},
            headers=headers,
        ).status_code
        == 422
    )


def test_synthesize_preview_caches_wav(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []

    class FakeTTS:
        async def synthesize(self, text: str) -> Any:
            calls.append(text)
            yield SimpleNamespace(frame=SimpleNamespace(data=b"\x00\x01" * 120))

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(voice_preview, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(voice_preview, "build_tts", lambda *_, **__: FakeTTS())

    first, hit1 = asyncio.run(voice_preview.synthesize_preview("Charon", "Hello turf"))
    second, hit2 = asyncio.run(voice_preview.synthesize_preview("Charon", "Hello turf"))

    assert (hit1, hit2) == (False, True)
    assert first == second
    assert calls == ["Hello turf"]
    with wave.open(io.BytesIO(first), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24000)
        assert wav.getnframes() == 120


def test_agent_turn_requires_agent_key_and_valid_payload() -> None:
    assert client.post("/agent/turn", json={"thread_id": "r", "text": "hi"}).status_code == 401
    assert (
        client.post(
            "/agent/turn",
            json={"thread_id": "r", "text": ""},
            headers={"X-Agent-Key": TEST_AGENT_KEY},
        ).status_code
        == 422
    )


def test_agent_turn_delegates_to_shared_brain(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeSupervisor:
        def get_state(self, config: dict[str, Any]) -> SimpleNamespace:
            captured["config"] = config
            return SimpleNamespace(values={"hangup": True})

    def fake_run_turn(
        supervisor: Any,
        messages: list[Any],
        text: str,
        *,
        thread_id: str,
        caller_phone: str | None = None,
    ) -> tuple[str, list[dict[str, str]]]:
        captured["caller_phone"] = caller_phone
        captured["supervisor"] = supervisor
        captured["messages"] = messages
        captured["text"] = text
        captured["thread_id"] = thread_id
        return "Payment link sent. Goodbye!", []

    monkeypatch.setattr(agent_brain, "get_supervisor", lambda: FakeSupervisor())
    monkeypatch.setattr(agent_brain, "run_turn", fake_run_turn)

    response = client.post(
        "/agent/turn",
        json={"thread_id": "turf-echo", "text": "yes"},
        headers={"X-Agent-Key": TEST_AGENT_KEY},
    )
    assert response.status_code == 200
    assert response.json() == {
        "reply": "Payment link sent. Goodbye!",
        "hangup": True,
        "confirming": False,
    }
    assert captured["text"] == "yes"
    assert captured["thread_id"] == "turf-echo"
    assert captured["messages"] == []
    assert captured["caller_phone"] is None
    assert captured["config"] == {"configurable": {"thread_id": "turf-echo"}}


def test_agent_turn_passes_the_caller_number_to_the_brain(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeSupervisor:
        def get_state(self, config: dict[str, Any]) -> SimpleNamespace:
            return SimpleNamespace(values={})

    def fake_run_turn(
        supervisor: Any,
        messages: list[Any],
        text: str,
        *,
        thread_id: str,
        caller_phone: str | None = None,
    ) -> tuple[str, list[dict[str, str]]]:
        captured["caller_phone"] = caller_phone
        return "ok", []

    monkeypatch.setattr(agent_brain, "get_supervisor", lambda: FakeSupervisor())
    monkeypatch.setattr(agent_brain, "run_turn", fake_run_turn)

    response = client.post(
        "/agent/turn",
        json={"thread_id": "t", "text": "hi", "caller_phone": "6381695683"},
        headers={"X-Agent-Key": TEST_AGENT_KEY},
    )
    assert response.status_code == 200
    assert captured["caller_phone"] == "6381695683"


def test_agent_turn_says_when_it_is_asking_for_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSupervisor:
        values: dict[str, Any] = {}

        def get_state(self, config: dict[str, Any]) -> SimpleNamespace:
            return SimpleNamespace(values=self.values)

    monkeypatch.setattr(agent_brain, "get_supervisor", lambda: FakeSupervisor())
    monkeypatch.setattr(agent_brain, "run_turn", lambda *a, **k: ("Shall I book it?", []))

    def confirming(values: dict[str, Any]) -> bool:
        FakeSupervisor.values = values
        response = client.post(
            "/agent/turn",
            json={"thread_id": "t", "text": "hi"},
            headers={"X-Agent-Key": TEST_AGENT_KEY},
        )
        assert response.status_code == 200
        return bool(response.json()["confirming"])

    assert confirming({"stage": "confirm"}) is True
    assert confirming({"stage": "collect"}) is False
    assert confirming({"stage": "confirm", "done": True}) is False
    assert confirming({}) is False


def _slow_brain(
    monkeypatch: pytest.MonkeyPatch, *, delay: float, fail: bool = False
) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            if fail:
                raise httpx.ConnectError("brain down")

        def json(self) -> object:
            return {"reply": "You are booked."}

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            return None

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, *args: object, **kwargs: object) -> FakeResponse:
            await asyncio.sleep(delay)
            return FakeResponse()

    monkeypatch.setattr("app.voice.agent.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr("app.voice.agent.FILLER_AFTER_S", 0.05)


def test_a_fast_turn_gets_no_filler(monkeypatch: pytest.MonkeyPatch) -> None:
    _slow_brain(monkeypatch, delay=0.0)
    brain = BrainAgent(thread_id="t")
    assert asyncio.run(_collect(brain, _ctx_with("yes"))) == ["You are booked."]


def test_a_slow_turn_says_it_is_checking_before_the_answer_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _slow_brain(monkeypatch, delay=0.3)
    brain = BrainAgent(thread_id="t")
    first = asyncio.run(_collect(brain, _ctx_with("yes")))
    second = asyncio.run(_collect(brain, _ctx_with("yes")))

    assert [chunks[-1] for chunks in (first, second)] == ["You are booked."] * 2
    # A filler, then a flush, then the reply. The flush matters: LiveKit holds a lone sentence
    # back until more text arrives, so without it the filler would only play with the answer.
    assert len(first) == 3 and len(second) == 3
    assert isinstance(first[1], FlushSentinel) and isinstance(second[1], FlushSentinel)
    # A different phrase next time so it never sounds like a recording.
    assert first[0] != second[0]


def test_the_filler_is_spoken_in_the_callers_language(monkeypatch: pytest.MonkeyPatch) -> None:
    _slow_brain(monkeypatch, delay=0.3)
    brain = BrainAgent(thread_id="t")
    brain.language = "hi-IN"
    chunks = asyncio.run(_collect(brain, _ctx_with("haan")))

    assert chunks[0] in HINDI_FILLERS
    brain.language = "ta-IN"  # no phrases for it: fall back to English rather than say nothing
    assert asyncio.run(_collect(brain, _ctx_with("yes")))[0] in ENGLISH_FILLERS


def test_a_slow_turn_that_then_fails_still_ends_with_the_apology(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _slow_brain(monkeypatch, delay=0.3, fail=True)
    chunks = asyncio.run(_collect(BrainAgent(thread_id="t"), _ctx_with("yes")))

    assert chunks[-1] == FALLBACK
    assert len(chunks) == 3  # filler, flush, apology


def test_brain_agent_tells_the_worker_only_when_confirming_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter([True, True, False])

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {"reply": "ok", "confirming": next(answers)}

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            return None

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, *args: object, **kwargs: object) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr("app.voice.agent.httpx.AsyncClient", FakeClient)
    changes: list[bool] = []
    brain = BrainAgent(thread_id="t", on_confirming=changes.append)
    for _ in range(3):
        asyncio.run(_collect(brain, _ctx_with("yes")))

    # Changing the STT languages restarts its stream, so only do it when the state flips.
    assert changes == [True, False]


def test_stt_hears_us_english_while_confirming_so_a_lone_yes_is_not_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "google_stt_mixed_language", True)
    assert stt_languages("en-IN") == ["en-IN"]
    # English only for now; measured on a real call, Google's en-IN model drops a lone "Yes",
    # so swap to en-US while asking for confirmation.
    assert stt_languages("en-IN", confirming=True) == ["en-US"]
    assert stt_languages("en-US", confirming=True) == ["en-US"]
    monkeypatch.setattr(settings, "google_stt_mixed_language", False)
    assert stt_languages("en-IN", confirming=True) == ["en-US"]


def test_placeholder_llm_keeps_livekit_pipeline_active() -> None:
    model = BrainPlaceholderLLM()
    assert isinstance(model, llm.LLM)
    with pytest.raises(NotImplementedError):
        model.chat(chat_ctx=llm.ChatContext())


def test_last_user_text_reads_livekit_transcript_content() -> None:
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content=["Who are you?"])
    ctx.add_message(role="assistant", content="Turf assistant")
    ctx.add_message(role="user", content=["Book ", "a turf"])
    assert last_user_text(ctx) == "Book a turf"


def _ctx_with(text: str) -> llm.ChatContext:
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content=[text])
    return ctx


async def _collect(brain: BrainAgent, ctx: llm.ChatContext) -> list[Any]:
    return [chunk async for chunk in brain.llm_node(ctx, [], ModelSettings())]


def test_brain_agent_calls_turn_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {"reply": "Link sent on WhatsApp. Goodbye!", "hangup": True}

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            captured["kwargs"] = kwargs

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(
            self, url: str, *, headers: dict[str, str], json: dict[str, Any]
        ) -> FakeResponse:
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr("app.voice.agent.httpx.AsyncClient", FakeClient)
    brain = BrainAgent(thread_id="turf-echo")
    assert asyncio.run(_collect(brain, _ctx_with("Book football tomorrow"))) == [
        "Link sent on WhatsApp. Goodbye!"
    ]
    assert brain.hangup is True
    assert captured["url"] == f"{settings.app_base_url.rstrip('/')}/agent/turn"
    assert captured["headers"] == {"X-Agent-Key": TEST_AGENT_KEY}
    assert captured["json"] == {"thread_id": "turf-echo", "text": "Book football tomorrow"}

    # A phone call also sends the number the caller rang from, so the brain never asks for it.
    phoned = BrainAgent(thread_id="turf-echo", caller_phone="6381695683")
    asyncio.run(_collect(phoned, _ctx_with("yes")))
    assert captured["json"] == {
        "thread_id": "turf-echo",
        "text": "yes",
        "caller_phone": "6381695683",
    }


def test_brain_agent_falls_back_on_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            return None

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(
            self, url: str, *, headers: dict[str, str], json: dict[str, Any]
        ) -> Any:
            raise httpx.ConnectError("api down")

    monkeypatch.setattr("app.voice.agent.httpx.AsyncClient", FakeClient)
    brain = BrainAgent(thread_id="turf-echo")
    assert asyncio.run(_collect(brain, _ctx_with("hello"))) == [FALLBACK]
    assert brain.hangup is False


def test_brain_agent_turn_cancels_on_barge_in(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            return None

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(
            self, url: str, *, headers: dict[str, str], json: dict[str, Any]
        ) -> Any:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
            raise AssertionError("unreachable")

    monkeypatch.setattr("app.voice.agent.httpx.AsyncClient", FakeClient)
    brain = BrainAgent(thread_id="turf-echo")

    async def run() -> None:
        gen = brain.llm_node(_ctx_with("hello"), [], ModelSettings())
        task: asyncio.Task[str | FlushSentinel] = asyncio.create_task(gen.__anext__())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await gen.aclose()

    asyncio.run(run())
    assert cancelled.is_set()


def test_turn_lock_serializes_overlapping_turns_on_one_call() -> None:
    inside = 0
    max_inside = 0
    guard = threading.Lock()

    def same_call() -> None:
        nonlocal inside, max_inside
        with agent_brain.turn_lock("call-1"):
            with guard:
                inside += 1
                max_inside = max(max_inside, inside)
            time.sleep(0.02)
            with guard:
                inside -= 1

    threads = [threading.Thread(target=same_call) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert max_inside == 1
    assert agent_brain._turn_locks == {}


def test_turn_lock_does_not_block_different_calls() -> None:
    first_entered = threading.Event()
    second_entered = threading.Event()
    release_first = threading.Event()

    def call_one() -> None:
        with agent_brain.turn_lock("call-1"):
            first_entered.set()
            release_first.wait(timeout=5)

    def call_two() -> None:
        assert first_entered.wait(timeout=5)
        with agent_brain.turn_lock("call-2"):
            second_entered.set()

    t1 = threading.Thread(target=call_one)
    t2 = threading.Thread(target=call_two)
    t1.start()
    t2.start()
    assert second_entered.wait(timeout=5)
    release_first.set()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert not t1.is_alive() and not t2.is_alive()
    assert agent_brain._turn_locks == {}


def test_caller_language_maps_detected_codes_to_voice_languages() -> None:
    assert caller_language("hi-IN", "en-IN", "हाँ") == "hi-IN"
    assert caller_language("hi", "en-IN", "नमस्ते") == "hi-IN"
    assert caller_language("en-IN", "hi-IN", "yes") == "en-IN"
    assert caller_language("en-US", "en-US", "yes") == "en-US"
    assert caller_language("ta-IN", "en-IN", "vanakkam") is None
    assert caller_language(None, "en-IN", "hello") is None


def test_hindi_label_without_hindi_letters_does_not_switch_to_hindi() -> None:
    # Google sometimes labels an English utterance as hi-IN; the transcript is the truth.
    assert caller_language("hi-IN", "en-IN", "yes") is None
    assert caller_language("hi-IN", "en-IN", "ok book it") is None
    assert caller_language("hi-IN", "en-IN", "") is None
    # A mix with even one Hindi letter is a real Hindi turn.
    assert caller_language("hi-IN", "en-IN", "ok हाँ") == "hi-IN"


def test_set_tts_language_keeps_voice_and_model() -> None:
    captured: dict[str, object] = {}

    class FakeTTS:
        def update_options(self, **kwargs: object) -> None:
            captured.update(kwargs)

    voice_preview.set_tts_language(FakeTTS(), "Kore", "hi-IN")  # type: ignore[arg-type]
    assert captured == {
        "language": "hi-IN",
        "voice_name": "Kore",
        "model_name": voice_preview.DEFAULT_TTS_MODEL,
    }


def test_agent_turn_translates_reply_into_the_callers_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str | None]] = []

    class FakeSupervisor:
        def get_state(self, config: dict[str, Any]) -> SimpleNamespace:
            return SimpleNamespace(values={})

    def fake_localize(text: str, language: str | None) -> str:
        seen.append((text, language))
        return "नमस्ते" if language == "hi-IN" else text

    monkeypatch.setattr(agent_brain, "get_supervisor", lambda: FakeSupervisor())
    monkeypatch.setattr(agent_brain, "run_turn", lambda *a, **k: ("Hello", []))
    monkeypatch.setattr(agent_brain, "localize_reply", fake_localize)
    headers = {"X-Agent-Key": TEST_AGENT_KEY}

    hindi = client.post(
        "/agent/turn",
        json={"thread_id": "t1", "text": "hi", "language": "hi-IN"},
        headers=headers,
    )
    plain = client.post("/agent/turn", json={"thread_id": "t1", "text": "hi"}, headers=headers)

    assert hindi.json()["reply"] == "नमस्ते"
    assert plain.json()["reply"] == "Hello"
    assert seen == [("Hello", "hi-IN"), ("Hello", None)]


def test_brain_agent_sends_the_callers_language(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {"reply": "ठीक है", "hangup": False}

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            return None

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(
            self, url: str, *, headers: dict[str, str], json: dict[str, Any]
        ) -> FakeResponse:
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr("app.voice.agent.httpx.AsyncClient", FakeClient)
    brain = BrainAgent(thread_id="turf-echo")
    brain.language = "hi-IN"
    asyncio.run(_collect(brain, _ctx_with("cricket khelna hai")))
    assert captured["json"] == {
        "thread_id": "turf-echo",
        "text": "cricket khelna hai",
        "language": "hi-IN",
    }
