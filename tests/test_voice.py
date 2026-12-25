"""Day 13: LiveKit STT worker wiring and join-token sanity checks."""

import pytest
from jose import jwt
from livekit.agents import AgentServer
from livekit.agents.types import NOT_GIVEN
from livekit.plugins import google

from app.core.config import settings
from app.voice.worker import build_stt, entrypoint, server
from scripts.livekit_cli_join import build_join_token
from tests.conftest import TEST_LIVEKIT_API_KEY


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
