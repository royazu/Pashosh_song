from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

import os

from app.database import (
    add_device,
    delete_device,
    grant_add_devices,
    identify_admin,
    init_db,
    on_hand,
    record_movement,
    set_inventory,
)
from app.models import Device, Movement, Operator
from app.schemas import (
    DeviceDeleteIn,
    DeviceIn,
    DeviceOut,
    GrantIn,
    IdentifyIn,
    InventoryIn,
    MovementIn,
    MovementOut,
    OperatorOut,
)

SessionLocal: sessionmaker | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global SessionLocal
    engine = init_db()
    SessionLocal = sessionmaker(bind=engine)
    yield


app = FastAPI(title="business-db", version="0.1.0", lifespan=lifespan)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


def session():
    if SessionLocal is None:
        raise HTTPException(status_code=503, detail="Database is not ready.")
    return SessionLocal()


def device_out(db, device: Device) -> DeviceOut:
    return DeviceOut(
        sku=device.sku,
        name=device.name,
        manufacturer=device.manufacturer,
        family=device.family,
        form_factor=device.form_factor,
        band=device.band,
        role=device.role,
        idf_use=device.idf_use,
        notes=device.notes,
        sources=list(device.sources or []),
        inventory_count=int(device.inventory_count or 0),
        on_hand=on_hand(db, device.sku),
    )


@app.get("/health")
def health() -> dict[str, str]:
    db = session()
    try:
        db.execute(text("SELECT 1"))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is not reachable.") from exc
    finally:
        db.close()
    return {"status": "ok", "service": "business-db"}


def admin_secret() -> str:
    return os.environ.get("ADMIN_SECRET", "").strip()


@app.post("/v1/operators/identify", response_model=OperatorOut)
def identify(body: IdentifyIn) -> OperatorOut:
    expected = admin_secret()
    if not expected or body.secret != expected:
        raise HTTPException(status_code=403, detail="Admin identification failed.")
    db = session()
    try:
        operator = identify_admin(db, body.actor_id)
        return OperatorOut(
            actor_id=operator.actor_id,
            role=operator.role,
            can_add_devices=operator.can_add_devices,
        )
    finally:
        db.close()


@app.get("/v1/operators/{actor_id}", response_model=OperatorOut)
def get_operator(actor_id: str) -> OperatorOut:
    db = session()
    try:
        operator = db.get(Operator, actor_id)
        if operator is None:
            raise HTTPException(status_code=404, detail="This user has not identified.")
        return OperatorOut(
            actor_id=operator.actor_id,
            role=operator.role,
            can_add_devices=operator.can_add_devices,
        )
    finally:
        db.close()


@app.post("/v1/operators/grant", response_model=OperatorOut)
def grant(body: GrantIn) -> OperatorOut:
    db = session()
    try:
        operator = grant_add_devices(db, actor_id=body.actor_id, granted_by=body.granted_by)
        return OperatorOut(
            actor_id=operator.actor_id,
            role=operator.role,
            can_add_devices=operator.can_add_devices,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    finally:
        db.close()


@app.post("/v1/devices", response_model=DeviceOut)
def create_device(body: DeviceIn) -> DeviceOut:
    db = session()
    try:
        device = add_device(db, actor_id=body.actor_id, fields=body.model_dump())
        return device_out(db, device)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        detail = str(exc)
        status = 409 if "already exists" in detail else 400
        raise HTTPException(status_code=status, detail=detail) from exc
    finally:
        db.close()


@app.post("/v1/devices/delete")
def remove_device(body: DeviceDeleteIn) -> dict[str, str]:
    db = session()
    try:
        removed = delete_device(db, actor_id=body.actor_id, sku=body.sku)
        return removed
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError:
        raise HTTPException(status_code=404, detail=f"No catalog device {body.sku}.")
    finally:
        db.close()


@app.post("/v1/devices/{sku}/inventory", response_model=DeviceOut)
def update_inventory(sku: str, body: InventoryIn) -> DeviceOut:
    db = session()
    try:
        device = set_inventory(
            db,
            actor_id=body.actor_id,
            sku=sku,
            inventory_count=body.inventory_count,
        )
        return device_out(db, device)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError:
        raise HTTPException(status_code=404, detail=f"No catalog device {sku}.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        db.close()


@app.get("/v1/devices", response_model=list[DeviceOut])
def list_devices(form_factor: str | None = Query(default=None)) -> list[DeviceOut]:
    db = session()
    try:
        query = db.query(Device).order_by(Device.sku)
        if form_factor:
            query = query.filter(Device.form_factor == form_factor)
        return [device_out(db, device) for device in query.all()]
    finally:
        db.close()


@app.get("/v1/devices/{sku}", response_model=DeviceOut)
def get_device(sku: str) -> DeviceOut:
    db = session()
    try:
        device = db.get(Device, sku)
        if device is None:
            raise HTTPException(status_code=404, detail=f"No catalog device {sku}.")
        return device_out(db, device)
    finally:
        db.close()


@app.post("/v1/movements", response_model=MovementOut)
def create_movement(body: MovementIn) -> MovementOut:
    db = session()
    try:
        movement, remaining = record_movement(
            db,
            sku=body.sku,
            direction=body.direction,
            quantity=body.quantity,
            person=body.person,
            note=body.note,
        )
        return MovementOut(
            id=movement.id,
            sku=movement.sku,
            direction=movement.direction,
            quantity=movement.quantity,
            person=movement.person,
            note=movement.note,
            on_hand=remaining,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail=f"No catalog device {body.sku}.")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    finally:
        db.close()


@app.get("/v1/movements", response_model=list[MovementOut])
def list_movements(sku: str | None = Query(default=None)) -> list[MovementOut]:
    db = session()
    try:
        query = db.query(Movement).order_by(Movement.id)
        if sku:
            query = query.filter(Movement.sku == sku)
        rows = []
        for movement in query.all():
            rows.append(
                MovementOut(
                    id=movement.id,
                    sku=movement.sku,
                    direction=movement.direction,
                    quantity=movement.quantity,
                    person=movement.person,
                    note=movement.note,
                    on_hand=on_hand(db, movement.sku),
                )
            )
        return rows
    finally:
        db.close()
