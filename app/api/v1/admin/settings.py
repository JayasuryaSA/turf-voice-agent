"""Admin voice/language/greeting settings and the read-only endpoint for the worker."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin, require_agent
from app.db.models.agent_config import AgentConfig
from app.schemas.agent_config import AgentSettingsOut, AgentSettingsUpdate
from app.services import agent_config

router = APIRouter(
    prefix="/admin/settings",
    tags=["admin-settings"],
    dependencies=[Depends(require_admin)],
)

worker_router = APIRouter(
    prefix="/agent",
    tags=["agent"],
    dependencies=[Depends(require_agent)],
)


@router.get("", response_model=AgentSettingsOut, summary="Get voice settings")
async def get_settings(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AgentConfig:
    return await agent_config.get_config(session)


@router.patch("", response_model=AgentSettingsOut, summary="Update voice settings")
async def patch_settings(
    payload: AgentSettingsUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AgentConfig:
    return await agent_config.update_config(session, payload)


@worker_router.get("/settings", response_model=AgentSettingsOut, summary="Worker voice settings")
async def get_worker_settings(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AgentConfig:
    return await agent_config.get_config(session)
