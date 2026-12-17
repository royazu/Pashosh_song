"""Postgres access for the catalog and the training ledger.

On-hand counts start at zero. The public catalog does not contain real quantities.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base, Device, Movement

CATALOG_PATH = Path(__file__).with_name("devices.json")


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL is not set.")
    return url


def make_engine(url: str):
    return create_engine(url, future=True)


def init_db(url: str | None = None, *, retries: int = 10):
    engine = make_engine(url or database_url())
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql("SELECT 1")
            break
        except Exception as exc:
            last_error = exc
            if attempt == retries - 1:
                raise
            time.sleep(1)
    else:
        if last_error:
            raise last_error
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as session:
        seed_devices(session)
    return engine


def seed_devices(session: Session) -> int:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    written = 0
    for row in catalog:
        device = session.get(Device, row["sku"])
        fields = {
            "name": row["name"],
            "manufacturer": row["manufacturer"],
            "family": row["family"],
            "form_factor": row["form_factor"],
            "band": row["band"],
            "role": row["role"],
            "idf_use": row["idf_use"],
            "notes": row["notes"],
            "sources": row["sources"],
        }
        if device is None:
            session.add(Device(sku=row["sku"], **fields))
            written += 1
        else:
            for key, value in fields.items():
                setattr(device, key, value)
    session.commit()
    return written


def on_hand(session: Session, sku: str) -> int:
    total = 0
    movements = session.scalars(select(Movement).where(Movement.sku == sku)).all()
    for movement in movements:
        if movement.direction == "received":
            total += movement.quantity
        elif movement.direction == "issued":
            total -= movement.quantity
    return total


def record_movement(
    session: Session,
    *,
    sku: str,
    direction: str,
    quantity: int,
    person: str,
    note: str | None,
) -> tuple[Movement, int]:
    device = session.get(Device, sku)
    if device is None:
        raise LookupError(sku)
    if direction == "issued" and on_hand(session, sku) < quantity:
        raise ValueError("Cannot issue more than the training ledger has on hand.")
    movement = Movement(
        sku=sku,
        direction=direction,
        quantity=quantity,
        person=person,
        note=note,
    )
    session.add(movement)
    session.commit()
    session.refresh(movement)
    return movement, on_hand(session, sku)
