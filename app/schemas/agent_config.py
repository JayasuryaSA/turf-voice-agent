from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

# Single source of truth for the admin API, cache key validation and the voice worker.
VoiceId = Literal["Aoede", "Charon", "Fenrir", "Kore", "Leda", "Orus", "Puck", "Zephyr"]
VoiceLanguage = Literal["en-IN", "en-US", "hi-IN"]
VOICE_IDS: tuple[str, ...] = get_args(VoiceId)
VOICE_LANGUAGES: tuple[str, ...] = get_args(VoiceLanguage)


class AgentSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    voice_id: str
    language: str
    greeting_override: str | None
    updated_at: datetime


class AgentSettingsUpdate(BaseModel):
    voice_id: VoiceId | None = None
    language: VoiceLanguage | None = None
    greeting_override: str | None = Field(default=None, max_length=500)
