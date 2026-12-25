"""Day 12 echo bot: LiveKit audio in → Silero VAD → same audio back.

Run with: uv run python -m app.voice.worker start
"""

from __future__ import annotations

import asyncio

import structlog
from livekit import rtc
from livekit.agents import AgentServer, AutoSubscribe, JobContext, cli, inference
from livekit.agents.vad import VADEventType

from app.core.config import settings

logger = structlog.get_logger(__name__)

server = AgentServer(
    ws_url=settings.livekit_url.get_secret_value(),
    api_key=settings.livekit_api_key.get_secret_value(),
    api_secret=settings.livekit_api_secret.get_secret_value(),
)

# 10 seconds of 10ms frames; keep 1 second of prefix audio before speech starts.
_MAX_FRAMES = 1000
_PREFIX_FRAMES = 100


@server.rtc_session(agent_name="turf-echo")
async def entrypoint(ctx: JobContext) -> None:
    """Publish an audio track that plays back each completed utterance."""
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    participant = await ctx.wait_for_participant()
    stream = rtc.AudioStream.from_participant(
        participant=participant,
        track_source=rtc.TrackSource.SOURCE_MICROPHONE,
    )
    vad = inference.VAD(model="silero", min_speech_duration=0.2, min_silence_duration=0.6)
    vad_stream = vad.stream()

    source = rtc.AudioSource(sample_rate=48000, num_channels=1)
    track = rtc.LocalAudioTrack.create_audio_track("echo", source)
    await ctx.room.local_participant.publish_track(
        track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
    )

    frames: asyncio.Queue[rtc.AudioFrame] = asyncio.Queue(maxsize=_MAX_FRAMES)
    is_echoing = False

    async def _set_state(state: str) -> None:
        await ctx.room.local_participant.set_attributes({"lk.agent.state": state})

    async def _process_input() -> None:
        async for audio_event in stream:
            if is_echoing:
                continue
            vad_stream.push_frame(audio_event.frame)
            if frames.full():
                frames.get_nowait()
            frames.put_nowait(audio_event.frame)

    async def _process_vad() -> None:
        nonlocal is_echoing
        await _set_state("listening")
        async for vad_event in vad_stream:
            if is_echoing:
                continue
            if vad_event.type == VADEventType.START_OF_SPEECH:
                recent: list[rtc.AudioFrame] = []
                while not frames.empty():
                    recent.append(frames.get_nowait())
                for frame in recent[-_PREFIX_FRAMES:]:
                    frames.put_nowait(frame)
            elif vad_event.type == VADEventType.END_OF_SPEECH:
                is_echoing = True
                logger.info("voice.echo.playback", room=ctx.room.name)
                await _set_state("speaking")
                try:
                    while not frames.empty():
                        await source.capture_frame(frames.get_nowait())
                finally:
                    is_echoing = False
                    await _set_state("listening")

    try:
        await asyncio.gather(_process_input(), _process_vad())
    finally:
        for resource in (stream, vad_stream, source):
            try:
                await resource.aclose()
            except Exception:
                logger.debug("voice.echo.close_failed", resource=type(resource).__name__)


if __name__ == "__main__":
    cli.run_app(server)
