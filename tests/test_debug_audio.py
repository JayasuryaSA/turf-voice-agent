from __future__ import annotations

import asyncio
import wave
from collections.abc import AsyncIterator
from pathlib import Path

from livekit import rtc

from app.voice.debug_audio import save_wav


def _frame(samples: int = 1600) -> rtc.AudioFrame:
    return rtc.AudioFrame(
        data=bytes(samples * 2), sample_rate=16000, num_channels=1, samples_per_channel=samples
    )


def test_caller_audio_is_saved_as_a_playable_wav(tmp_path: Path) -> None:
    async def frames() -> AsyncIterator[rtc.AudioFrame]:
        for _ in range(3):
            yield _frame()

    path = tmp_path / "calls" / "room-1.wav"
    asyncio.run(save_wav(frames(), path))

    with wave.open(str(path)) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        assert wav.getnframes() == 3 * 1600


def test_wav_is_closed_properly_when_the_call_drops_mid_stream(tmp_path: Path) -> None:
    async def frames() -> AsyncIterator[rtc.AudioFrame]:
        yield _frame()
        raise ConnectionError("room closed")

    path = tmp_path / "room-2.wav"
    try:
        asyncio.run(save_wav(frames(), path))
    except ConnectionError:
        pass

    # What was heard before the drop is still a valid file.
    with wave.open(str(path)) as wav:
        assert wav.getnframes() == 1600
