"""Day 13: LiveKit audio in -> Google Speech-to-Text -> final transcript logs.

Run with: uv run python -m app.voice.worker start
"""

from __future__ import annotations

import structlog
from livekit.agents import Agent, AgentServer, AgentSession, AutoSubscribe, JobContext, cli
from livekit.agents.types import NOT_GIVEN
from livekit.agents.voice.events import UserInputTranscribedEvent
from livekit.plugins import google, silero

from app.core.config import settings

logger = structlog.get_logger(__name__)

server = AgentServer(
    ws_url=settings.livekit_url.get_secret_value(),
    api_key=settings.livekit_api_key.get_secret_value(),
    api_secret=settings.livekit_api_secret.get_secret_value(),
)


def build_stt() -> google.STT:
    """Google Cloud STT via ADC (GOOGLE_APPLICATION_CREDENTIALS) or explicit file."""
    return google.STT(
        languages=settings.google_stt_language,
        credentials_file=settings.google_application_credentials or NOT_GIVEN,
    )


@server.rtc_session(agent_name="turf-echo")
async def entrypoint(ctx: JobContext) -> None:
    """Transcribe caller speech; no spoken reply yet."""
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    await ctx.wait_for_participant()

    session: AgentSession[None] = AgentSession(stt=build_stt(), vad=silero.VAD.load())

    @session.on("user_input_transcribed")
    def _on_transcript(ev: UserInputTranscribedEvent) -> None:
        if ev.is_final:
            logger.info("voice.stt.final", room=ctx.room.name, transcript=ev.transcript)
        else:
            logger.debug("voice.stt.interim", room=ctx.room.name, transcript=ev.transcript)

    await session.start(agent=Agent(instructions=""), room=ctx.room)


if __name__ == "__main__":
    cli.run_app(server)
