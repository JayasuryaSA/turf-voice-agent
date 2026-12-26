"""Day 15: LiveKit ears + mouth wired to the shared LangGraph brain over HTTP.

Run with: uv run python -m app.voice.worker dev
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
import structlog
from livekit.agents import AgentServer, AgentSession, AutoSubscribe, JobContext, cli
from livekit.agents.llm import ChatMessage
from livekit.agents.metrics import LLMMetrics, TTSMetrics
from livekit.agents.types import NOT_GIVEN
from livekit.agents.voice.events import (
    AgentStateChangedEvent,
    ConversationItemAddedEvent,
    MetricsCollectedEvent,
    SpeechCreatedEvent,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
    UserTranscriptionTimeoutEvent,
)
from livekit.plugins import google, silero

from app.core.config import settings
from app.schemas.agent_config import VOICE_IDS, VOICE_LANGUAGES
from app.services.agent_config import DEFAULT_GREETING, DEFAULT_LANGUAGE, DEFAULT_VOICE_ID
from app.services.voice_preview import build_tts
from app.telephony.caller_id import caller_phone_from_sip
from app.voice.agent import AGENT_NAME, BrainAgent, BrainPlaceholderLLM
from app.voice.debug_audio import record_caller_audio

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


# English only for now: no Hindi alternate. en-US kicks in while asking for confirmation
# (handled by stt_languages below), where Google's en-IN model was dropping a lone "Yes".
ALTERNATE_LANGUAGES: dict[str, list[str]] = {"en-IN": [], "hi-IN": []}
# Google's phrase boost: 0-20, higher biases harder towards the phrase.
STT_HINT_BOOST = 10.0
# Words every call needs; tests heard "yes" as "yas" and "proceed" as "procedure".
CONVERSATION_HINTS = ("yes", "proceed", "confirm", "I want to book", "book a turf")


def stt_languages(language: str, *, confirming: bool = False) -> list[str]:
    """Languages Google listens for; while confirming, US English replaces en-IN.

    Measured on a real call: with en-IN in the list Google drops a lone "Yes" (0.4 s) and hears
    "yes we can book" as "Vigyan book". US English hears both. Hindi stays available. en-IN is
    still better for names and dates, so it is only swapped while the caller is asked to confirm.
    """
    languages = [language]
    if settings.google_stt_mixed_language:
        languages += ALTERNATE_LANGUAGES.get(language, [])
    return ["en-US" if confirming and lg == "en-IN" else lg for lg in languages]


def build_stt(language: str = DEFAULT_LANGUAGE, hints: Sequence[str] = ()) -> google.STT:
    """Google Cloud STT via ADC (GOOGLE_APPLICATION_CREDENTIALS) or explicit file."""
    return google.STT(
        languages=stt_languages(language),
        keywords=[(hint, STT_HINT_BOOST) for hint in hints] if hints else NOT_GIVEN,
        credentials_file=settings.google_application_credentials or NOT_GIVEN,
    )


async def fetch_stt_hints() -> list[str]:
    """Facility and sport names from the public API, so STT favours words callers will say."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(f"{settings.app_base_url}/facilities")
            response.raise_for_status()
            data: object = response.json()
    except (httpx.HTTPError, ValueError):
        return []
    if not isinstance(data, list):
        return []

    hints: list[str] = []
    for facility in data:
        if not isinstance(facility, dict):
            continue
        names = [facility.get("name")]
        for sport in facility.get("sports") or []:
            name = sport.get("name") if isinstance(sport, dict) else None
            if name:
                names += [name, f"play {name}"]
        hints += [n for n in names if isinstance(n, str) and n and n not in hints]
    return hints


def caller_language(detected: str | None, admin_language: str, transcript: str) -> str | None:
    """Map the language Google heard to one of the admin-selectable voice languages.

    Google sometimes labels an English utterance as hi-IN (even writing the words in Devanagari-
    looking tokens), so we only trust a Hindi label when the transcript itself has Hindi letters.
    """
    primary = (detected or "").split("-")[0].lower()
    if primary == "hi":
        return "hi-IN" if any("\u0900" <= ch <= "\u097f" for ch in transcript) else None
    if primary == "en":
        return admin_language if admin_language.startswith("en") else "en-IN"
    return None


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


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    """Full voice ring: hear, reply with Gemini, speak in a Gemini voice."""
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    participant = await ctx.wait_for_participant()
    # A phone call says who is ringing; with it the agent never asks for the number.
    caller_phone = caller_phone_from_sip(participant.attributes, settings.exotel_virtual_number)
    logger.info("voice.caller.id", room=ctx.room.name, known=bool(caller_phone))
    if settings.voice_debug_audio_dir:
        record_caller_audio(ctx.room, settings.voice_debug_audio_dir)

    cfg, hints = await asyncio.gather(fetch_agent_settings(), fetch_stt_hints())
    tts = build_tts(cfg.voice_id, cfg.language)
    stt = build_stt(cfg.language, [*hints, *CONVERSATION_HINTS])

    def _listen_for_yes(confirming: bool) -> None:
        logger.info("voice.stt.languages", room=ctx.room.name, confirming=confirming)
        stt.update_options(languages=stt_languages(cfg.language, confirming=confirming))

    session: AgentSession[None] = AgentSession(
        stt=stt,
        llm=BrainPlaceholderLLM(),
        tts=tts,
        vad=silero.VAD.load(),
        allow_interruptions=True,
        # Fires when the VAD heard speech but no transcript came back (see voice.stt.empty).
        transcription_timeout=3.0,
    )
    # Include the agent's per-call identity so a reconnect never inherits hangup=True.
    brain = BrainAgent(
        thread_id=f"{ctx.room.name}:{ctx.room.local_participant.identity}",
        caller_phone=caller_phone,
        on_confirming=_listen_for_yes,
    )
    # Start in the admin's language; follow the caller if they switch.
    brain.language = cfg.language

    stt_final_at: float | None = None

    @session.on("user_input_transcribed")
    def _on_transcript(ev: UserInputTranscribedEvent) -> None:
        nonlocal stt_final_at
        if ev.is_final:
            stt_final_at = time.perf_counter()
            logger.info(
                "voice.stt.final",
                room=ctx.room.name,
                transcript=ev.transcript,
                language=ev.language,
            )
            # English only for now: the agent stays on the admin's language for the whole call.
        else:
            logger.debug("voice.stt.interim", room=ctx.room.name, transcript=ev.transcript)

    # These three show where a lost "yes" went: never heard (no speaking state), heard but not
    # transcribed (voice.stt.empty), or transcribed wrongly (voice.stt.final).
    @session.on("user_state_changed")
    def _on_user_state(ev: UserStateChangedEvent) -> None:
        logger.info("voice.user.state", room=ctx.room.name, state=ev.new_state)

    @session.on("agent_state_changed")
    def _on_agent_state(ev: AgentStateChangedEvent) -> None:
        logger.info("voice.agent.state", room=ctx.room.name, state=ev.new_state)

    @session.on("user_transcription_timeout")
    def _on_empty_transcript(ev: UserTranscriptionTimeoutEvent) -> None:
        logger.warning(
            "voice.stt.empty", room=ctx.room.name, speech_s=round(ev.speech_duration, 1)
        )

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

    @session.on("speech_created")
    def _on_speech(ev: SpeechCreatedEvent) -> None:
        if brain.hangup and ev.source == "generate_reply":

            async def _disconnect_after_playout() -> None:
                await ev.speech_handle.wait_for_playout()
                await ctx.room.disconnect()

            asyncio.create_task(_disconnect_after_playout())

    await session.start(agent=brain, room=ctx.room)
    await session.say(cfg.greeting)


if __name__ == "__main__":
    cli.run_app(server)
