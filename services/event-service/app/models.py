from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

Category = Literal["concert", "theatre", "sports", "other"]


class EventIn(BaseModel):
    name: str = Field(min_length=2, max_length=120, examples=["Jazz Night"])
    description: str = Field(default="", max_length=2000)
    category: Category
    city: str = Field(min_length=2, max_length=60, examples=["Izmir"])
    venue: str = Field(min_length=2, max_length=120, examples=["Arena Hall"])


class OccurrenceIn(BaseModel):
    starts_at: datetime = Field(examples=["2027-01-12T20:00:00+03:00"])
    sales_start: datetime = Field(examples=["2026-12-20T10:00:00+03:00"])
    sales_end: datetime = Field(examples=["2027-01-12T18:00:00+03:00"])


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=40, examples=["VIP"])
    price: Decimal = Field(gt=0, le=100000, decimal_places=2, examples=[1200])
    capacity: int = Field(gt=0, le=100000, examples=[50])


class CategoryUpdate(BaseModel):
    price: Optional[Decimal] = Field(default=None, gt=0, le=100000, decimal_places=2)
    capacity: Optional[int] = Field(default=None, gt=0, le=100000)


class ReserveIn(BaseModel):
    booking_ref: str = Field(min_length=4, max_length=40)
    ticket_category_id: str
    quantity: int = Field(gt=0, le=10)


class ReleaseIn(BaseModel):
    booking_ref: str
