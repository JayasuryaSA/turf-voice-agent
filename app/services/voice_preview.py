"""Gemini TTS synthesis and on-disk preview cache keyed by (voice_id, text)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import wave
from pathlib import Path

from google.cloud import texttospeech
from livekit.agents.types import NOT_GIVEN
from livekit.plugins import google

from app.core.config import settings
from app.services.agent_config import DEFAULT_LANGUAGE, DEFAULT_VOICE_ID

DEFAULT_TTS_MODEL = "gemini-2.5-flash-tts"
SAMPLE_RATE = 24_000
CACHE_DIR = Path("cache/voice_previews")


def build_tts(
    voice_id: str = DEFAULT_VOICE_ID,
    language: str = DEFAULT_LANGUAGE,
    audio_encoding: texttospeech.AudioEncoding = texttospeech.AudioEncoding.PCM,  # type: ignore[assignment]
) -> google.TTS:
    """Gemini TTS via Google Cloud ADC / GOOGLE_APPLICATION_CREDENTIALS."""
    return google.TTS(
        voice_name=voice_id,
        language=language,
        model_name=DEFAULT_TTS_MODEL,
        credentials_file=settings.google_application_credentials or NOT_GIVEN,
        audio_encoding=audio_encoding,
    )


def set_tts_language(tts: google.TTS, voice_id: str, language: str) -> None:
    """Switch the spoken language mid-call.

    update_options rebuilds the whole voice from the arguments it is given, so the voice
    name and model must be passed again or the call falls back to a default voice.
    """
    tts.update_options(language=language, voice_name=voice_id, model_name=DEFAULT_TTS_MODEL)


def _write_cache(path: Path, audio: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(audio)
    tmp.replace(path)


async def synthesize_preview(voice_id: str, text: str) -> tuple[bytes, bool]:
    """Return (wav_bytes, cache_hit). Cached audio is never regenerated."""
    key = hashlib.sha256(f"{voice_id}\0{text}".encode()).hexdigest()
    path = CACHE_DIR / f"{key}.wav"
    if path.exists():
        return path.read_bytes(), True

    pcm = bytearray()
    # Unary synthesize (preview) needs LINEAR16; PCM is for streaming only.
    tts = build_tts(voice_id, audio_encoding=texttospeech.AudioEncoding.LINEAR16)  # type: ignore[arg-type]
    try:
        async for chunk in tts.synthesize(text):
            pcm.extend(chunk.frame.data)
    finally:
        await tts.aclose()

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(bytes(pcm))
    audio = buffer.getvalue()

    await asyncio.to_thread(_write_cache, path, audio)
    return audio, False
