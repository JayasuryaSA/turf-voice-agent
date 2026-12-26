"""Single-row voice settings: admin edits via HTTP, worker reads via HTTP."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.agent_config import AgentConfig
from app.schemas.agent_config import AgentSettingsUpdate

DEFAULT_VOICE_ID = "Charon"
DEFAULT_LANGUAGE = "en-IN"
DEFAULT_GREETING = "Hello! Welcome. How can I help you today?"


async def get_config(session: AsyncSession) -> AgentConfig:
    async with session.begin():
        config = await session.get(AgentConfig, 1)
        if config is None:  # seed normally creates it; keep a fresh DB usable
            config = AgentConfig(id=1, voice_id=DEFAULT_VOICE_ID, language=DEFAULT_LANGUAGE)
            session.add(config)
            await session.flush()
    return config


async def update_config(session: AsyncSession, payload: AgentSettingsUpdate) -> AgentConfig:
    changes = payload.model_dump(exclude_unset=True)
    async with session.begin():
        config = await session.get(AgentConfig, 1)
        if config is None:
            config = AgentConfig(id=1, voice_id=DEFAULT_VOICE_ID, language=DEFAULT_LANGUAGE)
            session.add(config)
        for key, value in changes.items():
            setattr(config, key, value)
        await session.flush()
    return config
