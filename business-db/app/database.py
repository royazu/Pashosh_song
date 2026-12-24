"""Postgres access for the catalog and the training ledger.

On-hand counts start at zero. The public catalog does not contain real quantities.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base, Device, Movement, Operator

CATALOG_PATH = Path(__file__).with_name("devices.json")
CATALOG_LOCK = threading.Lock()
REQUIRED_DEVICE_FIELDS = (
    "sku",
    "name",
    "manufacturer",
    "family",
    "form_factor",
    "band",
    "role",
    "idf_use",
    "notes",
)
IDF_USE_VALUES = {"vendor_marketed", "reported", "confirmed_press"}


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
    ensure_schema(engine)
    Session = sessionmaker(bind=engine)
    with Session() as session:
        seed_devices(session)
    return engine


def ensure_schema(engine) -> None:
    inspector = inspect(engine)
    if "devices" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("devices")}
    if "inventory_count" not in columns:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE devices ADD COLUMN inventory_count INTEGER NOT NULL DEFAULT 0"
                )
            )


def catalog_path() -> Path:
    override = os.environ.get("DEVICES_JSON", "").strip()
    return Path(override) if override else CATALOG_PATH


def load_catalog() -> list[dict]:
    return json.loads(catalog_path().read_text(encoding="utf-8"))


def write_catalog(catalog: list[dict]) -> None:
    path = catalog_path()
    payload = json.dumps(catalog, ensure_ascii=False, indent=2) + "\n"
    path.write_text(payload, encoding="utf-8")


def normalize_sources(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [part.strip() for part in value.replace("\n", ",").split(",")]
        return [part for part in parts if part]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def missing_device_fields(fields: dict) -> list[str]:
    missing = []
    for name in REQUIRED_DEVICE_FIELDS:
        if not str(fields.get(name) or "").strip():
            missing.append(name)
    if not normalize_sources(fields.get("sources")):
        missing.append("sources")
    return missing


def catalog_count(value: object) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("inventory_count must be a whole number.")
    count = int(value)
    if count < 0:
        raise ValueError("inventory_count must be zero or more.")
    return count


def seed_devices(session: Session) -> int:
    catalog = load_catalog()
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
            "inventory_count": catalog_count(row.get("inventory_count", 0)),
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
    missing = missing_device_fields(fields)
    if missing:
        raise ValueError("Missing device fields: " + ", ".join(missing) + ".")
    sku = str(fields["sku"]).strip()
    idf_use = str(fields["idf_use"]).strip()
    if idf_use not in IDF_USE_VALUES:
        raise ValueError(
            "idf_use must be vendor_marketed, reported, or confirmed_press."
        )
    row = {
        "sku": sku,
        "name": str(fields["name"]).strip(),
        "manufacturer": str(fields["manufacturer"]).strip(),
        "family": str(fields["family"]).strip(),
        "form_factor": str(fields["form_factor"]).strip(),
        "band": str(fields["band"]).strip(),
        "role": str(fields["role"]).strip(),
        "idf_use": idf_use,
        "sources": normalize_sources(fields.get("sources")),
        "notes": str(fields["notes"]).strip(),
        "inventory_count": catalog_count(fields.get("inventory_count", 0)),
    }
    with CATALOG_LOCK:
        if session.get(Device, sku) is not None:
            raise ValueError(f"Catalog device {sku} already exists.")
        catalog = load_catalog()
        if any(str(item.get("sku") or "") == sku for item in catalog):
            raise ValueError(f"Catalog device {sku} already exists.")
        catalog.append(row)
        write_catalog(catalog)
        device = Device(**row)
        session.add(device)
        session.commit()
        session.refresh(device)
        return device


def require_catalog_writer(session: Session, actor_id: str, action: str) -> Operator:
    operator = session.get(Operator, actor_id)
    if operator is None or not operator.can_add_devices:
        raise PermissionError(f"This user cannot {action}.")
    return operator


def delete_device(session: Session, *, actor_id: str, sku: str) -> dict:
    require_catalog_writer(session, actor_id, "delete devices")
    sku = sku.strip()
    with CATALOG_LOCK:
        device = session.get(Device, sku)
        if device is None:
            raise LookupError(sku)
        removed = {"sku": device.sku, "name": device.name}
        catalog = [
            item
            for item in load_catalog()
            if str(item.get("sku") or "") != sku
        ]
        write_catalog(catalog)
        session.query(Movement).filter(Movement.sku == sku).delete()
        session.delete(device)
        session.commit()
        return removed


def set_inventory(
    session: Session, *, actor_id: str, sku: str, inventory_count: object
) -> Device:
    require_catalog_writer(session, actor_id, "set inventory counts")
    sku = sku.strip()
    count = catalog_count(inventory_count)
    with CATALOG_LOCK:
        device = session.get(Device, sku)
        if device is None:
            raise LookupError(sku)
        catalog = load_catalog()
        found = False
        for item in catalog:
            if str(item.get("sku") or "") == sku:
                item["inventory_count"] = count
                found = True
                break
        if not found:
            raise LookupError(sku)
        write_catalog(catalog)
        device.inventory_count = count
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
