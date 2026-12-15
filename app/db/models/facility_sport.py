from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class FacilitySport(Base):
    """Which sport can be played where. The price belongs to the facility.

    A many-to-many link that carries data of its own, so it is a model and not
    a bare join table.
    """

    __tablename__ = "facility_sport"
    __table_args__ = (
        UniqueConstraint("facility_id", "sport_id"),
        CheckConstraint("max_parallel >= 1", name="max_parallel_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"))
    sport_id: Mapped[int] = mapped_column(ForeignKey("sport.id"))
    # How many bookings of this sport can share one hour (2 = two cricket nets).
    max_parallel: Mapped[int] = mapped_column(server_default="1")
    is_active: Mapped[bool] = mapped_column(server_default=true())
