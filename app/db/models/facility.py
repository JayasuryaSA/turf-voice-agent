from enum import StrEnum

from sqlalchemy import CheckConstraint, String, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.db.models.common import pg_enum


class FacilityKind(StrEnum):
    GROUND = "ground"  # several sports, one at a time
    COURT = "court"  # a single sport


class Facility(Base):
    __tablename__ = "facility"
    __table_args__ = (
        CheckConstraint("price_per_slot_paise >= 0", name="price_not_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[FacilityKind] = mapped_column(pg_enum(FacilityKind, "facility_kind"))
    # Local opening hours per weekday: {"mon": "06:00-23:00", ...}. Missing day = closed.
    open_hours: Mapped[dict[str, str]] = mapped_column(JSONB)
    # One hour of this place, whatever sport is played. Whole paise, as Razorpay
    # uses it; floats would lose paise.
    price_per_slot_paise: Mapped[int]
    is_active: Mapped[bool] = mapped_column(server_default=true())
