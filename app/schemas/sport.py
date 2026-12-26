from pydantic import BaseModel, ConfigDict, Field


class SportCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9-]+$", examples=["football"])
    name: str = Field(min_length=1, max_length=80, examples=["Football"])


class SportUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80, examples=["Football"])


class SportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    is_active: bool


class PublicSportOut(SportOut):
    facility_sport_id: int
