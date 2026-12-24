from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class IdentifyIn(BaseModel):
    actor_id: str = Field(min_length=1, max_length=64)
    secret: str = Field(min_length=1, max_length=200)


class GrantIn(BaseModel):
    actor_id: str = Field(min_length=1, max_length=64)
    granted_by: str = Field(min_length=1, max_length=64)


class OperatorOut(BaseModel):
    actor_id: str
    role: str
    can_add_devices: bool


class DeviceIn(BaseModel):
    actor_id: str = Field(min_length=1, max_length=64)
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    manufacturer: str = Field(min_length=1, max_length=200)
    family: str = Field(min_length=1, max_length=120)
    form_factor: str = Field(min_length=1, max_length=40)
    band: str = Field(min_length=1, max_length=160)
    role: str = Field(min_length=1)
    idf_use: str = Field(min_length=1, max_length=40)
    notes: str = Field(min_length=1)
    sources: list[str] = Field(min_length=1)
    inventory_count: int = Field(default=0, ge=0, le=1_000_000)


class DeviceDeleteIn(BaseModel):
    actor_id: str = Field(min_length=1, max_length=64)
    sku: str = Field(min_length=1, max_length=64)


class InventoryIn(BaseModel):
    actor_id: str = Field(min_length=1, max_length=64)
    inventory_count: int = Field(ge=0, le=1_000_000)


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
    inventory_count: int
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
