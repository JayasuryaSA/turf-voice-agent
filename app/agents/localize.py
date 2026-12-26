"""Speak the brain's reply in the caller's language."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.subagents.base import default_model

logger = structlog.get_logger(__name__)

# ISO 639-1 prefix -> language name. Add a line here to support another language.
LANGUAGE_NAMES = {"hi": "Hindi"}
PROMPT = """You translate a voice assistant's spoken reply into {language}.
Keep names of facilities, sports and people exactly as written.
Keep numbers, dates, times, phone numbers and URLs exactly as written.
Use simple, polite, conversational {language}, as it would be said aloud.
If the reply is already in {language}, return it unchanged.
Return only the translation."""


@lru_cache(maxsize=1)
def _translator() -> Any:  # noqa: ANN401
    return default_model()


def localize_reply(text: str, language: str | None, model: Any | None = None) -> str:  # noqa: ANN401
    """Translate `text` into the caller's language; any failure keeps the original reply."""
    name = LANGUAGE_NAMES.get((language or "").split("-")[0].lower())
    if name is None:
        return text
    try:
        response = (model or _translator()).invoke(
            [SystemMessage(content=PROMPT.format(language=name)), HumanMessage(content=text)]
        )
    except Exception:
        # A failed translation must never break the call: speak the English reply instead.
        logger.warning("voice.localize.error", language=language, exc_info=True)
        return text
    content = response.content
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content).strip() or text
