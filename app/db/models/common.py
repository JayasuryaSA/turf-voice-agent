"""Column helpers shared by the models."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import Enum, func
from sqlalchemy.orm import Mapped, mapped_column


def pg_enum(enum_class: type[StrEnum], name: str) -> Enum:
    """A real Postgres enum type storing the values ("held"), not the names ("HELD")."""
    return Enum(enum_class, name=name, values_callable=lambda cls: [item.value for item in cls])


class CreatedAt:
    # Filled by the database, so every writer agrees on the clock.
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
