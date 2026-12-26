"""LiveKit ears and mouth: every spoken turn goes to the shared LangGraph brain."""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator
from typing import Any

import httpx
import structlog
from livekit.agents import Agent, ModelSettings, llm

from app.core.config import settings

logger = structlog.get_logger(__name__)
FALLBACK = "Sorry, I couldn't reach the booking system. Please try again."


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

    def __init__(self, *, thread_id: str) -> None:
        super().__init__(instructions="Speak the booking assistant's replies clearly and briefly.")
        self.thread_id = thread_id
        self.hangup = False
        # Language the caller last spoke (e.g. "hi-IN"); the brain replies in it.
        self.language: str | None = None

    async def llm_node(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings: ModelSettings,
    ) -> AsyncGenerator[str, None]:
        _ = tools, model_settings
        text = last_user_text(chat_ctx)
        if not text:
            return

        body = {"thread_id": self.thread_id, "text": text}
        if self.language:
            body["language"] = self.language
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{settings.app_base_url.rstrip('/')}/agent/turn",
                    headers={"X-Agent-Key": settings.agent_api_key.get_secret_value()},
                    json=body,
                )
                response.raise_for_status()
                data: Any = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("voice.brain.error", thread_id=self.thread_id, error=str(exc))
            yield FALLBACK
            return

        # The "voice.llm.reply" log also counts the time spent speaking; this is the thinking time.
        logger.info(
            "voice.brain.turn",
            thread_id=self.thread_id,
            brain_ms=round((time.perf_counter() - started) * 1000),
        )
        reply = data.get("reply") if isinstance(data, dict) else None
        self.hangup = bool(data.get("hangup")) if isinstance(data, dict) else False
        yield reply if isinstance(reply, str) and reply.strip() else FALLBACK
