import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.models.facility import FacilityKind
from app.schemas.sport import PublicSportOut

_WEEKDAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
_WINDOW = re.compile(r"^(\d{1,2}):00-(\d{1,2}):00$")


class FacilityCreate(BaseModel):
    slug: str = Field(
        min_length=1, max_length=80, pattern=r"^[a-z0-9-]+$", examples=["main-ground"]
    )
    name: str = Field(min_length=1, max_length=80, examples=["Main Ground"])
    kind: FacilityKind = Field(examples=["ground"])
    open_hours: dict[str, str] = Field(
        examples=[{"mon": "06:00-23:00", "sat": "00:00-24:00"}]
    )
    price_per_slot_paise: int = Field(ge=0, examples=[100_000])

    @field_validator("open_hours")
    @classmethod
    def validate_windows(cls, value: dict[str, str]) -> dict[str, str]:
        for day, window in value.items():
            if day not in _WEEKDAYS:
                raise ValueError(f"unknown weekday {day!r}")
            match = _WINDOW.fullmatch(window)
            if match is None:
                raise ValueError(f"invalid window {window!r}; use HH:00-HH:00")
            start, end = int(match.group(1)), int(match.group(2))
            if not 0 <= start < end <= 24:
                raise ValueError(f"invalid window {window!r}")
        return value


class FacilityUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80, examples=["Main Ground"])
    open_hours: dict[str, str] | None = Field(
        default=None, examples=[{"mon": "06:00-23:00"}]
    )
    price_per_slot_paise: int | None = Field(default=None, ge=0, examples=[100_000])

    @field_validator("open_hours")
    @classmethod
    def validate_windows(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return FacilityCreate.validate_windows(value) if value is not None else None


class FacilityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    kind: FacilityKind
    open_hours: dict[str, str]
    price_per_slot_paise: int
    is_active: bool


class PublicFacilityOut(FacilityOut):
    sports: list[PublicSportOut]
