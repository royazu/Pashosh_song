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

from app.models import Base, Device, Movement, Operator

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


MISSING = "not in the public catalog"


def identify_admin(session: Session, actor_id: str) -> Operator:
    operator = session.get(Operator, actor_id)
    if operator is None:
        operator = Operator(actor_id=actor_id, role="admin", can_add_devices=True)
        session.add(operator)
    else:
        operator.role = "admin"
        operator.can_add_devices = True
    session.commit()
    session.refresh(operator)
    return operator


def grant_add_devices(session: Session, *, actor_id: str, granted_by: str) -> Operator:
    granter = session.get(Operator, granted_by)
    if granter is None or granter.role != "admin":
        raise PermissionError("Only an admin can grant permission to add devices.")
    operator = session.get(Operator, actor_id)
    if operator is None:
        operator = Operator(actor_id=actor_id, role="writer", can_add_devices=True)
        session.add(operator)
    else:
        operator.can_add_devices = True
        if operator.role != "admin":
            operator.role = "writer"
    session.commit()
    session.refresh(operator)
    return operator


def add_device(session: Session, *, actor_id: str, fields: dict) -> Device:
    operator = session.get(Operator, actor_id)
    if operator is None or not operator.can_add_devices:
        raise PermissionError("This user cannot add devices.")
    sku = str(fields["sku"]).strip()
    if session.get(Device, sku) is not None:
        raise ValueError(f"Catalog device {sku} already exists.")
    device = Device(
        sku=sku,
        name=str(fields.get("name") or "").strip() or MISSING,
        manufacturer=str(fields.get("manufacturer") or "").strip() or MISSING,
        family=str(fields.get("family") or "").strip() or MISSING,
        form_factor=str(fields.get("form_factor") or "").strip() or MISSING,
        band=str(fields.get("band") or "").strip() or MISSING,
        role=str(fields.get("role") or "").strip() or MISSING,
        idf_use=str(fields.get("idf_use") or "").strip() or MISSING,
        notes=str(fields.get("notes") or "").strip() or MISSING,
        sources=list(fields.get("sources") or []),
    )
    session.add(device)
    session.commit()
    session.refresh(device)
    return device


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
