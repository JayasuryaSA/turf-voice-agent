from sqlalchemy import String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Sport(Base):
    __tablename__ = "sport"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    # Soft-disable only: rows are never deleted, old bookings still point at them.
    is_active: Mapped[bool] = mapped_column(server_default=true())
