"""Day 12: LiveKit echo worker wiring and join-token sanity checks."""

from jose import jwt
from livekit.agents import AgentServer

from app.voice.worker import entrypoint, server
from scripts.livekit_cli_join import build_join_token
from tests.conftest import TEST_LIVEKIT_API_KEY


def test_join_token_has_room_grant() -> None:
    token = build_join_token("turf-echo", "cli-check")
    claims = jwt.decode(token, key="", options={"verify_signature": False})
    assert claims["iss"] == TEST_LIVEKIT_API_KEY
    assert claims["sub"] == "cli-check"
    assert claims["video"]["roomJoin"] is True
    assert claims["video"]["room"] == "turf-echo"


def test_worker_registers_echo_entrypoint() -> None:
    assert isinstance(server, AgentServer)
    assert callable(entrypoint)
