"""Day 14: LiveKit audio in -> Google STT -> Gemini LLM -> Gemini TTS -> audio out.

Run with: uv run python -m app.voice.worker dev
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx
import structlog
from livekit.agents import Agent, AgentServer, AgentSession, AutoSubscribe, JobContext, cli
from livekit.agents.llm import ChatMessage
from livekit.agents.metrics import LLMMetrics, TTSMetrics
from livekit.agents.types import NOT_GIVEN
from livekit.agents.voice.events import (
    ConversationItemAddedEvent,
    MetricsCollectedEvent,
    UserInputTranscribedEvent,
)
from livekit.plugins import google, silero

from app.core.config import settings
from app.schemas.agent_config import VOICE_IDS, VOICE_LANGUAGES
from app.services.agent_config import DEFAULT_GREETING, DEFAULT_LANGUAGE, DEFAULT_VOICE_ID
from app.services.voice_preview import build_tts

logger = structlog.get_logger(__name__)

server = AgentServer(
    ws_url=settings.livekit_url.get_secret_value(),
    api_key=settings.livekit_api_key.get_secret_value(),
    api_secret=settings.livekit_api_secret.get_secret_value(),
)


@dataclass(frozen=True)
class WorkerSettings:
    voice_id: str = DEFAULT_VOICE_ID
    language: str = DEFAULT_LANGUAGE
    greeting: str = DEFAULT_GREETING


def build_stt() -> google.STT:
    """Google Cloud STT via ADC (GOOGLE_APPLICATION_CREDENTIALS) or explicit file."""
    return google.STT(
        languages=settings.google_stt_language,
        credentials_file=settings.google_application_credentials or NOT_GIVEN,
    )


def build_llm() -> google.LLM:
    """Gemini LLM via AI Studio key, same model as the text agent."""
    return google.LLM(
        model=settings.gemini_model,
        api_key=settings.google_api_key.get_secret_value(),
    )


async def fetch_agent_settings() -> WorkerSettings:
    """Read admin voice settings over HTTP; fall back to local defaults if API is down."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(
                f"{settings.app_base_url}/agent/settings",
                headers={"X-Agent-Key": settings.agent_api_key.get_secret_value()},
            )
            response.raise_for_status()
            data: object = response.json()
    except httpx.HTTPError:
        return WorkerSettings()

    if not isinstance(data, dict):
        return WorkerSettings()
    voice_id, language = data.get("voice_id"), data.get("language")
    if voice_id not in VOICE_IDS or language not in VOICE_LANGUAGES:
        return WorkerSettings()
    greeting = data.get("greeting_override")
    return WorkerSettings(
        voice_id=voice_id,
        language=language,
        greeting=greeting if isinstance(greeting, str) and greeting else DEFAULT_GREETING,
    )


@server.rtc_session(agent_name="turf-echo")
async def entrypoint(ctx: JobContext) -> None:
    """Full voice ring: hear, reply with Gemini, speak in a Gemini voice."""
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    await ctx.wait_for_participant()

    cfg = await fetch_agent_settings()
    session: AgentSession[None] = AgentSession(
        stt=build_stt(),
        llm=build_llm(),
        tts=build_tts(cfg.voice_id, cfg.language),
        vad=silero.VAD.load(),
    )

    stt_final_at: float | None = None

    @session.on("user_input_transcribed")
    def _on_transcript(ev: UserInputTranscribedEvent) -> None:
        nonlocal stt_final_at
        if ev.is_final:
            stt_final_at = time.perf_counter()
            logger.info("voice.stt.final", room=ctx.room.name, transcript=ev.transcript)
        else:
            logger.debug("voice.stt.interim", room=ctx.room.name, transcript=ev.transcript)

    @session.on("conversation_item_added")
    def _on_llm_reply(ev: ConversationItemAddedEvent) -> None:
        if isinstance(ev.item, ChatMessage) and ev.item.role == "assistant":
            elapsed_ms = (
                round((time.perf_counter() - stt_final_at) * 1000)
                if stt_final_at is not None
                else None
            )
            logger.info("voice.llm.reply", room=ctx.room.name, stt_to_llm_ms=elapsed_ms)

    @session.on("metrics_collected")
    def _on_metrics(ev: MetricsCollectedEvent) -> None:
        metrics = ev.metrics
        if isinstance(metrics, LLMMetrics):
            logger.info(
                "voice.latency",
                room=ctx.room.name,
                stage="llm",
                ttft_ms=round(metrics.ttft * 1000),
            )
        elif isinstance(metrics, TTSMetrics):
            logger.info(
                "voice.latency",
                room=ctx.room.name,
                stage="tts",
                ttfb_ms=round(metrics.ttfb * 1000),
            )

    await session.start(
        agent=Agent(
            instructions="You are a friendly turf-booking voice assistant. Keep replies short."
        ),
        room=ctx.room,
    )
    await session.say(cfg.greeting)


if __name__ == "__main__":
    cli.run_app(server)
