from datetime import datetime

from sqlalchemy import CheckConstraint, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class AgentConfig(Base):
    """Voice settings the admin can change. The table holds exactly one row, id 1."""

    __tablename__ = "agent_config"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)
    # Fetch updated_at as part of the write; async code cannot lazy-load it later.
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    voice_id: Mapped[str] = mapped_column(String(50), server_default="priya")
    language: Mapped[str] = mapped_column(String(10), server_default="en-IN")
    greeting_override: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
