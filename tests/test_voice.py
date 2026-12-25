"""Day 13-14: LiveKit voice worker wiring, agent settings and cached TTS previews."""

from __future__ import annotations

import asyncio
import io
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jose import jwt
from livekit.agents import AgentServer
from livekit.agents.types import NOT_GIVEN
from livekit.plugins import google
from pydantic import ValidationError

from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.schemas.agent_config import VOICE_IDS, AgentSettingsUpdate
from app.services import voice_preview
from app.voice.worker import (
    WorkerSettings,
    build_llm,
    build_stt,
    entrypoint,
    fetch_agent_settings,
    server,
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


def test_build_stt_passes_language_and_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeSTT:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(google, "STT", FakeSTT)
    monkeypatch.setattr(settings, "google_stt_language", "en-IN")
    monkeypatch.setattr(settings, "google_application_credentials", "")

    build_stt()

    assert captured == {"languages": "en-IN", "credentials_file": NOT_GIVEN}

    monkeypatch.setattr(settings, "google_application_credentials", "C:/tmp/sa.json")
    build_stt()
    assert captured["credentials_file"] == "C:/tmp/sa.json"


def test_build_llm_passes_model_and_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeLLM:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(google, "LLM", FakeLLM)
    build_llm()
    assert captured == {
        "model": settings.gemini_model,
        "api_key": settings.google_api_key.get_secret_value(),
    }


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
    monkeypatch.setattr(voice_preview, "build_tts", lambda *_: FakeTTS())

    first, hit1 = asyncio.run(voice_preview.synthesize_preview("Charon", "Hello turf"))
    second, hit2 = asyncio.run(voice_preview.synthesize_preview("Charon", "Hello turf"))

    assert (hit1, hit2) == (False, True)
    assert first == second
    assert calls == ["Hello turf"]
    with wave.open(io.BytesIO(first), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24000)
        assert wav.getnframes() == 120
