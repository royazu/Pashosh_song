from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DeviceOut(BaseModel):
    sku: str
    name: str
    manufacturer: str
    family: str
    form_factor: str
    band: str
    role: str
    idf_use: str
    notes: str
    sources: list[str]
    on_hand: int


class MovementIn(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    direction: Literal["received", "issued"]
    quantity: int = Field(ge=1, le=1000)
    person: str = Field(min_length=1, max_length=120)
    note: str | None = None


class MovementOut(BaseModel):
    id: int
    sku: str
    direction: str
    quantity: int
    person: str
    note: str | None
    on_hand: int
