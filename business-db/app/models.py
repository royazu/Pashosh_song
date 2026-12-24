"""Public catalog devices and the training custody ledger."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON


class Base(DeclarativeBase):
    pass


class Device(Base):
    __tablename__ = "devices"

    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    manufacturer: Mapped[str] = mapped_column(String(200))
    family: Mapped[str] = mapped_column(String(120))
    form_factor: Mapped[str] = mapped_column(String(40))
    band: Mapped[str] = mapped_column(String(160))
    role: Mapped[str] = mapped_column(Text)
    idf_use: Mapped[str] = mapped_column(String(40))
    notes: Mapped[str] = mapped_column(Text)
    sources: Mapped[list] = mapped_column(JSON)
    inventory_count: Mapped[int] = mapped_column(Integer, default=0)


class Operator(Base):
    """A Telegram user who may add catalog devices."""

    __tablename__ = "operators"

    actor_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    can_add_devices: Mapped[bool] = mapped_column(default=False)


class Movement(Base):
    __tablename__ = "movements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(ForeignKey("devices.sku"), index=True)
    direction: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[int] = mapped_column(Integer)
    person: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
