"""FastAPI entry point: wiring only. Business logic goes in app/services/."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import structlog
from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin.bookings import router as admin_bookings_router
from app.api.v1.admin.escalations import router as admin_escalations_router
from app.api.v1.admin.facilities import router as admin_facilities_router
from app.api.v1.admin.knowledge import router as admin_knowledge_router
from app.api.v1.admin.pricing import router as admin_pricing_router
from app.api.v1.admin.refunds import router as admin_refunds_router
from app.api.v1.admin.settings import router as admin_settings_router
from app.api.v1.admin.settings import worker_router as agent_settings_router
from app.api.v1.admin.sports import router as admin_sports_router
from app.api.v1.admin.voice import router as admin_voice_router
from app.api.v1.agent import router as agent_brain_router
from app.api.v1.auth import router as auth_router
from app.api.v1.bookings import router as bookings_router
from app.api.v1.escalations import router as escalations_router
from app.api.v1.facilities import router as facilities_router
from app.api.v1.kb import router as kb_router
from app.api.v1.payments import router as payments_router
from app.api.v1.slots import router as slots_router
from app.api.v1.webhooks.razorpay import router as razorpay_webhook_router
from app.api.v1.webhooks.telegram import router as telegram_webhook_router
from app.core.config import settings
from app.core.db import engine, get_session
from app.core.errors import AppError
from app.core.logging import RequestIdMiddleware, configure_logging

configure_logging(settings.app_log_level)
log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    log.info("app.started", env=settings.app_env)
    yield
    await engine.dispose()
    log.info("app.stopped")


TAGS_METADATA: list[dict[str, str]] = [
    {"name": "admin", "description": "Single-admin login and identity (env-backed credentials)."},
    {"name": "admin-facilities", "description": "Create, update and soft-disable facilities."},
    {"name": "admin-sports", "description": "Create, update and soft-disable sports."},
    {
        "name": "admin-pricing",
        "description": "Link sports to facilities and set parallel capacity.",
    },
    {
        "name": "admin-bookings",
        "description": "Read-only booking view, filterable by day/place/sport.",
    },
    {
        "name": "admin-escalations",
        "description": "Review and resolve human-escalation requests.",
    },
    {
        "name": "admin-refunds",
        "description": "Review refund requests (approval is a Telegram action).",
    },
    {
        "name": "admin-kb",
        "description": "Upload and index knowledge documents for the info agent.",
    },
    {"name": "admin-settings", "description": "Admin voice, language and greeting settings."},
    {"name": "admin-voice", "description": "Generate cached Gemini TTS voice previews."},
    {
        "name": "agent",
        "description": "Read-only endpoints for the LiveKit voice worker (agent key).",
    },
    {
        "name": "agent-brain",
        "description": "Shared LangGraph turn endpoint used by the voice worker (agent key).",
    },

    {
        "name": "facilities",
        "description": "Public catalogue of active facilities and their sports.",
    },
    {"name": "kb", "description": "Public knowledge-base search for grounded answers."},
    {"name": "slots", "description": "Public one-hour availability with remaining capacity."},
    {
        "name": "bookings",
        "description": "Public hold, status and cancellation-request endpoints.",
    },
    {
        "name": "escalations",
        "description": "Create human-escalation requests (agent key).",
    },
    {
        "name": "payments",
        "description": "Create Razorpay payment links for held bookings (agent key).",
    },
    {
        "name": "webhooks",
        "description": "Provider webhooks (Razorpay signature + Telegram secret token).",
    },
]

app = FastAPI(
    title="Turf Booking Voice Agent",
    version="0.1.0",
    description=(
        "Booking API for a single-location turf. The voice agent calls the public "
        "routers over HTTP; admin routers require a JWT from POST /admin/login."
    ),
    openapi_tags=TAGS_METADATA,
    lifespan=lifespan,
)
app.add_middleware(RequestIdMiddleware)
app.include_router(auth_router)
app.include_router(admin_facilities_router)
app.include_router(admin_sports_router)
app.include_router(admin_pricing_router)
app.include_router(admin_bookings_router)
app.include_router(admin_escalations_router)
app.include_router(admin_refunds_router)
app.include_router(admin_knowledge_router)
app.include_router(admin_settings_router)
app.include_router(admin_voice_router)
app.include_router(agent_settings_router)
app.include_router(agent_brain_router)
app.include_router(facilities_router)
app.include_router(kb_router)
app.include_router(slots_router)
app.include_router(bookings_router)
app.include_router(escalations_router)
app.include_router(payments_router)
app.include_router(razorpay_webhook_router)
app.include_router(telegram_webhook_router)


@app.exception_handler(AppError)
async def handle_app_error(_: Request, error: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status,
        content={"code": error.code, "message": error.message},
    )


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    db: Literal["ok", "error"]


@app.get("/health")
async def health(
    response: Response, session: Annotated[AsyncSession, Depends(get_session)]
) -> Health:
    try:
        await session.execute(text("SELECT 1"))
    except Exception:  # whatever the cause, the answer is "database unavailable"
        log.exception("health.db_unreachable")
        response.status_code = 503
        return Health(status="degraded", db="error")
    return Health(status="ok", db="ok")
