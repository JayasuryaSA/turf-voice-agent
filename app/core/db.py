"""Async engine (it owns the connection pool), session dependency and model base."""

from collections.abc import AsyncIterator
from datetime import datetime
from typing import ClassVar

from sqlalchemy import DateTime, MetaData
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

engine = create_async_engine(
    settings.app_database_url.get_secret_value(),
    pool_pre_ping=True,  # replace connections the database has dropped
    connect_args={"timeout": 5},  # fail fast when the database is down
)
# expire_on_commit=False: objects stay readable after commit. In async code a
# lazy reload would raise instead of querying.
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    # Every datetime column keeps its timezone. Slot times are compared across
    # servers, so a naive timestamp would be a bug waiting to happen.
    type_annotation_map: ClassVar = {datetime: DateTime(timezone=True)}
    # Predictable constraint names, so later migrations can refer to them.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, always closed."""
    async with SessionLocal() as session:
        yield session
