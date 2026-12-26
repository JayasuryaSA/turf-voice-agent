from pydantic import BaseModel, ConfigDict, Field


class PricingCreate(BaseModel):
    facility_id: int = Field(gt=0, examples=[1])
    sport_id: int = Field(gt=0, examples=[1])
    max_parallel: int = Field(default=1, ge=1, examples=[1])


class PricingUpdate(BaseModel):
    max_parallel: int | None = Field(default=None, ge=1, examples=[2])


class PricingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    facility_id: int
    sport_id: int
    max_parallel: int
    is_active: bool
