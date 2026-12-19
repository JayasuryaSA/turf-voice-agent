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

from app.api.v1.auth import router as auth_router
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


app = FastAPI(title="Turf Booking Voice Agent", lifespan=lifespan)
app.add_middleware(RequestIdMiddleware)
app.include_router(auth_router)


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
