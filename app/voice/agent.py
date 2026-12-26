"""LiveKit ears and mouth: every spoken turn goes to the shared LangGraph brain."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Callable
from typing import Any

import httpx
import structlog
from livekit.agents import Agent, ModelSettings, llm
from livekit.agents.types import FlushSentinel

from app.core.config import settings

logger = structlog.get_logger(__name__)
FALLBACK = "Sorry, I couldn't reach the booking system. Please try again."
# The worker registers under this name; a SIP dispatch rule must ask for it or nobody answers.
AGENT_NAME = "turf-echo"
# A normal turn answers in about a second; past this the caller gets a spoken "one moment".
FILLER_AFTER_S = 1.5
ENGLISH_FILLERS = ("Okay, let me check that.", "One moment, I'm checking.")
# Gender-neutral on purpose: Hindi verbs change with the speaker, these do not.
HINDI_FILLERS = ("ठीक है, एक मिनट।", "जी, एक पल रुकिए।")


def last_user_text(chat_ctx: llm.ChatContext) -> str:
    """Return the most recent non-empty user transcript from the LiveKit chat context."""
    for item in reversed(chat_ctx.messages()):
        if item.role != "user":
            continue
        content = item.content
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            text = "".join(part for part in content if isinstance(part, str)).strip()
            if text:
                return text
    return ""


class BrainPlaceholderLLM(llm.LLM[Any]):
    """Satisfies LiveKit's pipeline-model check; BrainAgent.llm_node owns generation."""

    def chat(self, *args: Any, **kwargs: Any) -> llm.LLMStream:
        raise NotImplementedError("BrainAgent.llm_node handles all turns")


class BrainAgent(Agent):
    """Overrides llm_node so LiveKit speaks whatever the shared graph decides."""

    def __init__(
        self,
        *,
        thread_id: str,
        caller_phone: str | None = None,
        on_confirming: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__(instructions="Speak the booking assistant's replies clearly and briefly.")
        self.thread_id = thread_id
        # From the phone call's caller ID, so the brain never has to ask for it.
        self.caller_phone = caller_phone
        self.hangup = False
        # True while the caller is asked to confirm a booking; on_confirming hears each change.
        self.confirming = False
        self._on_confirming = on_confirming
        self._fillers_spoken = 0  # alternates the phrase so it never sounds like a recording
        # Language the caller last spoke (e.g. "hi-IN"); the brain replies in it.
        self.language: str | None = None

    async def _ask_brain(self, body: dict[str, str]) -> Any:  # noqa: ANN401
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{settings.app_base_url.rstrip('/')}/agent/turn",
                headers={"X-Agent-Key": settings.agent_api_key.get_secret_value()},
                json=body,
            )
            response.raise_for_status()
            return response.json()

    def _filler(self) -> str:
        phrases = HINDI_FILLERS if (self.language or "").startswith("hi") else ENGLISH_FILLERS
        phrase = phrases[self._fillers_spoken % len(phrases)]
        self._fillers_spoken += 1
        return phrase

    async def llm_node(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings: ModelSettings,
    ) -> AsyncGenerator[str | FlushSentinel, None]:
        _ = tools, model_settings
        text = last_user_text(chat_ctx)
        if not text:
            return

        body = {"thread_id": self.thread_id, "text": text}
        if self.language:
            body["language"] = self.language
        if self.caller_phone:
            body["caller_phone"] = self.caller_phone
        started = time.perf_counter()
        ask = asyncio.create_task(self._ask_brain(body))
        try:
            # A slow turn (a hold, a payment link) is dead air on a phone: say we are on it.
            done, _ = await asyncio.wait({ask}, timeout=FILLER_AFTER_S)
            if not done:
                yield self._filler()
                # Without this, LiveKit holds a lone sentence until the answer arrives to join it.
                yield FlushSentinel()
            data: Any = await ask
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("voice.brain.error", thread_id=self.thread_id, error=str(exc))
            yield FALLBACK
            return
        finally:
            ask.cancel()  # does nothing once answered; stops the request if the caller barged in

        # The "voice.llm.reply" log also counts the time spent speaking; this is the thinking time.
        logger.info(
            "voice.brain.turn",
            thread_id=self.thread_id,
            brain_ms=round((time.perf_counter() - started) * 1000),
        )
        reply = data.get("reply") if isinstance(data, dict) else None
        self.hangup = bool(data.get("hangup")) if isinstance(data, dict) else False
        confirming = bool(data.get("confirming")) if isinstance(data, dict) else False
        if confirming != self.confirming:
            self.confirming = confirming
            if self._on_confirming:
                self._on_confirming(confirming)
        yield reply if isinstance(reply, str) and reply.strip() else FALLBACK
