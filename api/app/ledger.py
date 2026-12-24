"""HTTP calls from the assistant to the training ledger."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import quote


def business_db_url() -> str:
    return os.environ.get("BUSINESS_DB_URL", "http://business-db:8080").rstrip("/")


def request_json(
    method: str,
    url: str,
    payload: dict | None = None,
    *,
    opener=urllib.request.urlopen,
    timeout: float = 10,
) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read().decode()
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        detail = raw
        try:
            parsed = json.loads(raw)
            detail = parsed.get("detail", raw)
        except json.JSONDecodeError:
            pass
        return {"ok": False, "status": exc.code, "detail": detail}
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"ok": False, "status": 503, "detail": "The training ledger port is not reachable."}
    return {"ok": True, "body": json.loads(raw) if raw else {}}


def lookup_device(sku: str, *, opener=urllib.request.urlopen) -> dict:
    url = f"{business_db_url()}/v1/devices/{quote(sku, safe='')}"
    return request_json("GET", url, opener=opener)


def list_catalog(form_factor: str | None = None, *, opener=urllib.request.urlopen) -> dict:
    url = f"{business_db_url()}/v1/devices"
    if form_factor:
        url = f"{url}?form_factor={quote(form_factor, safe='')}"
    return request_json("GET", url, opener=opener)


def get_operator(actor_id: str, *, opener=urllib.request.urlopen) -> dict:
    url = f"{business_db_url()}/v1/operators/{quote(actor_id, safe='')}"
    return request_json("GET", url, opener=opener)


def identify_admin(actor_id: str, secret: str, *, opener=urllib.request.urlopen) -> dict:
    return request_json(
        "POST",
        f"{business_db_url()}/v1/operators/identify",
        {"actor_id": actor_id, "secret": secret},
        opener=opener,
    )


def grant_add_devices(actor_id: str, granted_by: str, *, opener=urllib.request.urlopen) -> dict:
    return request_json(
        "POST",
        f"{business_db_url()}/v1/operators/grant",
        {"actor_id": actor_id, "granted_by": granted_by},
        opener=opener,
    )


def add_device(fields: dict, *, opener=urllib.request.urlopen) -> dict:
    return request_json("POST", f"{business_db_url()}/v1/devices", fields, opener=opener)


def delete_device(sku: str, actor_id: str, *, opener=urllib.request.urlopen) -> dict:
    return request_json(
        "POST",
        f"{business_db_url()}/v1/devices/delete",
        {"sku": sku, "actor_id": actor_id},
        opener=opener,
    )


def set_inventory(
    sku: str,
    actor_id: str,
    inventory_count: int,
    *,
    opener=urllib.request.urlopen,
) -> dict:
    return request_json(
        "POST",
        f"{business_db_url()}/v1/devices/{quote(sku, safe='')}/inventory",
        {"actor_id": actor_id, "inventory_count": inventory_count},
        opener=opener,
    )


def record_handover(
    sku: str,
    direction: str,
    quantity: int,
    person: str,
    note: str | None = None,
    *,
    opener=urllib.request.urlopen,
) -> dict:
    if direction not in {"received", "issued"}:
        return {"ok": False, "status": 400, "detail": "direction must be received or issued."}
    if quantity < 1:
        return {"ok": False, "status": 400, "detail": "quantity must be at least 1."}
    payload = {
        "sku": sku,
        "direction": direction,
        "quantity": quantity,
        "person": person,
        "note": note or None,
    }
    return request_json("POST", f"{business_db_url()}/v1/movements", payload, opener=opener)
