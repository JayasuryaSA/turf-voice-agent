from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Slot(Base):
    """One hour of one facility. It exists to be locked.

    There is deliberately no sport and no "used" counter here. Football and
    cricket at 7pm on the same ground must fight over the same row, and how full
    the hour is comes from counting its live bookings. A row is created the first
    time someone tries to book that hour.
    """

    __tablename__ = "slot"
    __table_args__ = (
        UniqueConstraint("facility_id", "start_at"),
        CheckConstraint("end_at = start_at + interval '1 hour'", name="one_hour"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"))
    start_at: Mapped[datetime]
    end_at: Mapped[datetime]
