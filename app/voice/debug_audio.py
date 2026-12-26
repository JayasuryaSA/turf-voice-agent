"""Debug only: keep what the worker hears from the caller, to tell a bad line from a bad STT.

Off unless VOICE_DEBUG_AUDIO_DIR is set. The files are real callers' voices: delete them after use.
"""

from __future__ import annotations

import asyncio
import wave
from collections.abc import AsyncIterable
from pathlib import Path

import structlog
from livekit import rtc

logger = structlog.get_logger(__name__)
SAMPLE_RATE = 16000  # what the STT is given
_tasks: set[asyncio.Task[None]] = set()


async def save_wav(frames: AsyncIterable[rtc.AudioFrame], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        async for frame in frames:
            wav.writeframes(bytes(frame.data))


def record_caller_audio(room: rtc.Room, folder: str) -> None:
    """Write the caller's audio to <folder>/<room name>.wav until the call ends."""
    path = Path(folder) / f"{room.name}.wav"
    started = False

    async def _save(track: rtc.Track) -> None:
        stream = rtc.AudioStream(track, sample_rate=SAMPLE_RATE, num_channels=1)
        try:
            await save_wav((event.frame async for event in stream), path)
        except Exception:
            logger.exception("voice.debug_audio.failed", room=room.name)
        else:
            logger.info("voice.debug_audio.saved", room=room.name, path=str(path))

    def _start(track: rtc.Track) -> None:
        nonlocal started
        if started or track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        started = True
        task = asyncio.create_task(_save(track))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)

    # Only remote tracks arrive here, i.e. the caller's: the agent's own voice is not included.
    room.on("track_subscribed", lambda track, _pub, _participant: _start(track))
    for participant in room.remote_participants.values():
        for publication in participant.track_publications.values():
            if publication.track is not None:
                _start(publication.track)
