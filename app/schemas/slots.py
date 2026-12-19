from datetime import datetime

from pydantic import BaseModel, Field


class SlotOfferOut(BaseModel):
    start_at: datetime = Field(examples=["2030-01-07T07:00:00+05:30"])
    end_at: datetime = Field(examples=["2030-01-07T08:00:00+05:30"])
    remaining_capacity: int = Field(ge=0, examples=[1])
    price_per_slot_paise: int = Field(ge=0, examples=[100_000])
