"""Tool-calling assistant for the catalog and the training ledger.

The model chooses list_catalog, search_catalog, lookup_device, record_handover,
add_device, delete_device, set_inventory, or grant_add_devices.
Ledger counts are training figures. Catalog inventory counts are stored per device.
"""

from __future__ import annotations

import json
import os

from app.chat import NOT_IN_CATALOG, ChatUnavailable, chat_model, passages_block
from app.ledger import (
    add_device,
    delete_device,
    get_operator,
    grant_add_devices,
    list_catalog,
    lookup_device,
    record_handover,
    set_inventory,
)
from app.rag import search_pdfs

AGENT_SYSTEM = """You are a training assistant for a public communications-equipment catalog.
You decide which tool to call.
Use list_catalog when the user asks which devices are in the catalog, or asks for a list by form factor.
Each catalog item has an inventory_count. Include that count when you list or describe catalog items.
Use search_catalog for what a device is, its published band, role, or notes.
Use lookup_device for one SKU such as ELB-ELYNX-PNR1000. It returns the catalog inventory count and the training on-hand count.
If the user names a device but not its SKU, search_catalog first and read the SKU from the passage.
Use add_device only when the identified user asks to add a new catalog device. The caller identity is already known. Do not ask the user to prove they are admin.
A new device needs sku, name, manufacturer, family, form_factor, band, role, idf_use, sources, and notes.
idf_use is vendor_marketed, reported, or confirmed_press. sources is one or more public URLs.
inventory_count is optional when adding a device. If the user does not give a count, use 0. Do not invent a count.
If the user wants to add a device and any of those fields is missing, ask for the missing fields. Do not invent them, and do not call add_device until every field is present.
When add_device reports missing fields, ask the user for those fields.
Use delete_device only when the identified user asks to remove a catalog device. If the SKU is missing, ask for it. Do not delete a device unless the user asked to delete it.
Use set_inventory only when the identified user asks to set the inventory count of a catalog SKU. If the SKU or the count is missing, ask for it. Do not invent a count.
Use grant_add_devices only when an admin asks to let another Telegram user id add devices.
Use record_handover only when the user asks to receive or issue a device.
direction is received or issued. person is the name they gave, or "training desk" if they gave none.
Training on-hand counts come from receipts and issues. Catalog inventory_count is the stored count for that item. Prices in the catalog are not real.
Never invent a band, price, quantity, or procedure.
If a search or lookup says a fact is missing, say it is not in the public catalog.
When you use a search passage, cite the file and page.
Reply in the language of the user, Hebrew or English.
You may use **double asterisks** for a short bold label. Do not use other Markdown."""


def caller_can_add_devices(actor_id: str | None, *, opener) -> bool | None:
    if not actor_id:
        return False
    result = get_operator(actor_id, opener=opener)
    if result.get("ok"):
        return bool((result.get("body") or {}).get("can_add_devices"))
    if result.get("status") == 404:
        return False
    return None


def system_prompt(language: str | None, can_add_devices: bool | None = None) -> str:
    prompt = AGENT_SYSTEM
    if language == "he":
        prompt += "\nThe user chose Hebrew. Reply in Hebrew."
    elif language == "en":
        prompt += "\nThe user chose English. Reply in English."
    if can_add_devices is True:
        prompt += (
            "\nThis Telegram user is identified and may add devices. "
            "If they ask to add a device, collect any missing fields and then call add_device. "
            "If they ask to delete a device, call delete_device. "
            "If they ask to set an inventory count, call set_inventory. "
            "Do not say they lack permission."
        )
    elif can_add_devices is False:
        prompt += (
            "\nThis Telegram user may not add, delete, or change catalog inventory. "
            "If they ask to add or delete a device, or to set an inventory count, "
            "tell them to send /identify admin and the admin secret."
        )
    return prompt


def _whole_number(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("quantity must be a whole number.")
    number = int(value)
    if number < 1:
        raise ValueError("quantity must be at least 1.")
    return number


def _inventory_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("inventory_count must be a whole number.")
    number = int(value)
    if number < 0:
        raise ValueError("inventory_count must be zero or more.")
    return number


def perform_search(query: str, *, k: int, search, state: dict) -> str:
    found = search(query, k=k)
    hits = list(found.get("hits") or [])
    state["actions"].append({"tool": "search_catalog", "query": query, "hits": len(hits)})
    for hit in hits:
        state["citations"].append(
            {"source": hit.get("source", ""), "page": hit.get("page", 0)}
        )
    if not hits:
        return found.get("message") or NOT_IN_CATALOG
    return passages_block(query, hits)


def perform_list(form_factor: str, *, opener, state: dict) -> str:
    wanted = form_factor.strip() or None
    result = list_catalog(wanted, opener=opener)
    devices = result.get("body") if result.get("ok") else None
    count = len(devices) if isinstance(devices, list) else 0
    state["actions"].append(
        {
            "tool": "list_catalog",
            "form_factor": wanted or "",
            "count": count,
            "ok": bool(result.get("ok")),
        }
    )
    if not result.get("ok"):
        return f"Catalog list failed: {result.get('detail')}"
    if not isinstance(devices, list) or not devices:
        if wanted:
            return f"No catalog devices have form factor {wanted}."
        return "The catalog list is empty."
    lines = []
    for device in devices:
        lines.append(
            f"{device.get('sku')} | {device.get('name')} | "
            f"{device.get('form_factor')} | band: {device.get('band')} | "
            f"inventory: {device.get('inventory_count', 0)}"
        )
    header = f"{len(lines)} catalog devices"
    if wanted:
        header = f"{len(lines)} catalog devices with form factor {wanted}"
    return header + ":\n" + "\n".join(lines)


def perform_lookup(sku: str, *, opener, state: dict) -> str:
    result = lookup_device(sku, opener=opener)
    state["actions"].append({"tool": "lookup_device", "sku": sku, "ok": result.get("ok")})
    if not result.get("ok"):
        return f"Lookup failed: {result.get('detail')}"
    body = result["body"]
    return (
        f"{body['sku']} {body['name']}. Published band: {body['band']}. "
        f"Inventory count: {body.get('inventory_count', 0)}. "
        f"Training on hand: {body['on_hand']}."
    )


def perform_record(
    sku: str,
    direction: str,
    quantity: object,
    person: str,
    note: str | None,
    *,
    opener,
    state: dict,
) -> str:
    try:
        amount = _whole_number(quantity)
    except ValueError as exc:
        state["actions"].append({"tool": "record_handover", "sku": sku, "ok": False})
        return str(exc)
    result = record_handover(
        sku, direction, amount, person, note, opener=opener
    )
    action = {
        "tool": "record_handover",
        "sku": sku,
        "direction": direction,
        "quantity": amount,
        "ok": bool(result.get("ok")),
    }
    if result.get("ok"):
        action["on_hand"] = result["body"].get("on_hand")
    state["actions"].append(action)
    if not result.get("ok"):
        return f"Handover was not recorded: {result.get('detail')}"
    body = result["body"]
    return (
        f"Recorded {body['direction']} {body['quantity']} of {body['sku']} "
        f"for {body['person']}. Training on hand is now {body['on_hand']}."
    )


ADD_FIELDS = (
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


def _sources(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [part.strip() for part in value.replace("\n", ",").split(",")]
        return [part for part in parts if part]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def missing_add_fields(args: dict) -> list[str]:
    missing = [name for name in ADD_FIELDS if not str(args.get(name) or "").strip()]
    if not _sources(args.get("sources")):
        missing.append("sources")
    return missing


def perform_add(args: dict, *, actor_id: str | None, opener, state: dict) -> str:
    sku = str(args.get("sku") or "").strip()
    if not actor_id:
        state["actions"].append({"tool": "add_device", "sku": sku, "ok": False})
        return "Identify first. Send /identify admin and the admin secret."
    missing = missing_add_fields(args)
    if missing:
        state["actions"].append(
            {"tool": "add_device", "sku": sku, "ok": False, "missing": missing}
        )
        return (
            "The device was not added. Ask the user for these missing fields: "
            + ", ".join(missing)
            + ". Do not invent values."
        )
    fields = {
        "actor_id": actor_id,
        "sku": sku,
        "name": str(args.get("name") or "").strip(),
        "manufacturer": str(args.get("manufacturer") or "").strip(),
        "family": str(args.get("family") or "").strip(),
        "form_factor": str(args.get("form_factor") or "").strip(),
        "band": str(args.get("band") or "").strip(),
        "role": str(args.get("role") or "").strip(),
        "idf_use": str(args.get("idf_use") or "").strip(),
        "notes": str(args.get("notes") or "").strip(),
        "sources": _sources(args.get("sources")),
        "inventory_count": 0,
    }
    if args.get("inventory_count") not in (None, ""):
        try:
            fields["inventory_count"] = _inventory_count(args.get("inventory_count"))
        except ValueError as exc:
            state["actions"].append({"tool": "add_device", "sku": sku, "ok": False})
            return str(exc)
    result = add_device(fields, opener=opener)
    state["actions"].append({"tool": "add_device", "sku": sku, "ok": bool(result.get("ok"))})
    if not result.get("ok"):
        return f"Device was not added: {result.get('detail')}"
    body = result["body"]
    return (
        f"Added {body['sku']} {body['name']} to the inventory JSON list "
        f"with inventory count {body.get('inventory_count', 0)}. "
        "PDF search still reads the indexed manual, so this new device is in the JSON catalog, not in the PDF."
    )


def perform_delete(sku: str, *, actor_id: str | None, opener, state: dict) -> str:
    sku = sku.strip()
    if not actor_id:
        state["actions"].append({"tool": "delete_device", "sku": sku, "ok": False})
        return "Identify first. Send /identify admin and the admin secret."
    if not sku:
        state["actions"].append({"tool": "delete_device", "sku": sku, "ok": False})
        return "The device was not deleted. Ask the user for the SKU. Do not invent it."
    result = delete_device(sku, actor_id, opener=opener)
    state["actions"].append(
        {"tool": "delete_device", "sku": sku, "ok": bool(result.get("ok"))}
    )
    if not result.get("ok"):
        return f"Device was not deleted: {result.get('detail')}"
    body = result["body"]
    return (
        f"Deleted {body['sku']} {body['name']} from the catalog JSON list and the ledger."
    )


def perform_set_inventory(
    sku: str,
    inventory_count: object,
    *,
    actor_id: str | None,
    opener,
    state: dict,
) -> str:
    sku = sku.strip()
    if not actor_id:
        state["actions"].append({"tool": "set_inventory", "sku": sku, "ok": False})
        return "Identify first. Send /identify admin and the admin secret."
    if not sku:
        state["actions"].append({"tool": "set_inventory", "sku": sku, "ok": False})
        return "The inventory count was not set. Ask the user for the SKU. Do not invent it."
    if inventory_count in (None, ""):
        state["actions"].append({"tool": "set_inventory", "sku": sku, "ok": False})
        return (
            "The inventory count was not set. Ask the user for the inventory count. "
            "Do not invent it."
        )
    try:
        count = _inventory_count(inventory_count)
    except ValueError as exc:
        state["actions"].append({"tool": "set_inventory", "sku": sku, "ok": False})
        return str(exc)
    result = set_inventory(sku, actor_id, count, opener=opener)
    action = {"tool": "set_inventory", "sku": sku, "ok": bool(result.get("ok"))}
    if result.get("ok"):
        action["inventory_count"] = result["body"].get("inventory_count")
    state["actions"].append(action)
    if not result.get("ok"):
        return f"Inventory count was not set: {result.get('detail')}"
    body = result["body"]
    return (
        f"Set inventory count of {body['sku']} {body['name']} to {body['inventory_count']}."
    )


def perform_grant(actor_id: str, *, granted_by: str | None, opener, state: dict) -> str:
    target = actor_id.strip()
    if not granted_by:
        state["actions"].append({"tool": "grant_add_devices", "actor_id": target, "ok": False})
        return "Identify as admin before granting permission."
    result = grant_add_devices(target, granted_by, opener=opener)
    state["actions"].append(
        {"tool": "grant_add_devices", "actor_id": target, "ok": bool(result.get("ok"))}
    )
    if not result.get("ok"):
        return f"Permission was not granted: {result.get('detail')}"
    return f"Telegram user {target} can now add devices."


def dispatch(
    name: str,
    args: dict,
    *,
    k: int,
    search,
    opener,
    state: dict,
    actor_id: str | None = None,
) -> str:
    if name == "list_catalog":
        return perform_list(str(args.get("form_factor") or ""), opener=opener, state=state)
    if name == "search_catalog":
        return perform_search(str(args.get("query") or ""), k=k, search=search, state=state)
    if name == "lookup_device":
        return perform_lookup(str(args.get("sku") or ""), opener=opener, state=state)
    if name == "add_device":
        return perform_add(args, actor_id=actor_id, opener=opener, state=state)
    if name == "delete_device":
        return perform_delete(
            str(args.get("sku") or ""),
            actor_id=actor_id,
            opener=opener,
            state=state,
        )
    if name == "set_inventory":
        return perform_set_inventory(
            str(args.get("sku") or ""),
            args.get("inventory_count"),
            actor_id=actor_id,
            opener=opener,
            state=state,
        )
    if name == "grant_add_devices":
        return perform_grant(
            str(args.get("actor_id") or ""),
            granted_by=actor_id,
            opener=opener,
            state=state,
        )
    if name == "record_handover":
        return perform_record(
            str(args.get("sku") or ""),
            str(args.get("direction") or ""),
            args.get("quantity", 0),
            str(args.get("person") or "training desk"),
            args.get("note") or None,
            opener=opener,
            state=state,
        )
    return f"Unknown tool {name}."


def run_tool(
    name: str,
    args: dict,
    *,
    k: int,
    search,
    opener,
    state: dict,
    actor_id: str | None = None,
) -> str:
    """Run one tool and turn a crash into a short result for the model."""
    try:
        return dispatch(
            name,
            args,
            k=k,
            search=search,
            opener=opener,
            state=state,
            actor_id=actor_id,
        )
    except Exception:
        state["actions"].append({"tool": name, "ok": False})
        return "The tool failed. Ask the user to try again."


def run_agent(message: str, *, step, invoke, history: list[dict] | None = None) -> dict:
    history = [dict(turn) for turn in history or []]
    history.append({"role": "user", "content": message})
    state = {"citations": [], "actions": []}
    for _ in range(5):
        decision = step(history)
        if decision["type"] == "final":
            text = str(decision.get("text") or "").strip()
            if not text:
                raise ChatUnavailable("Gemini returned an empty answer.")
            only_empty_search = (
                len(state["actions"]) == 1
                and state["actions"][0].get("tool") == "search_catalog"
                and state["actions"][0].get("hits") == 0
            )
            return {
                "answer": text,
                "citations": state["citations"],
                "actions": state["actions"],
                "answerable": not only_empty_search,
            }
        calls = decision.get("calls") or []
        if decision.get("message") is not None:
            history.append({"role": "assistant", "message": decision["message"]})
        for call in calls:
            try:
                result = invoke(call["name"], call.get("args") or {}, state)
            except Exception:
                result = "The tool failed. Ask the user to try again."
                state["actions"].append({"tool": call["name"], "ok": False})
            history.append(
                {
                    "role": "tool",
                    "name": call["name"],
                    "id": call.get("id") or call["name"],
                    "content": result,
                }
            )
    raise ChatUnavailable("The assistant stopped before it answered.")


def extend_with_tool_result(contents: list, model_content, tool_content) -> list:
    """Keep the model's tool-call content, including its thought signature."""
    contents.append(model_content)
    contents.append(tool_content)
    return contents


def _call_name(name: str) -> str:
    return name.split(":")[-1]


def _finish(text: str, state: dict) -> dict:
    if not text:
        raise ChatUnavailable("Gemini returned an empty answer.")
    only_empty_search = (
        len(state["actions"]) == 1
        and state["actions"][0].get("tool") == "search_catalog"
        and state["actions"][0].get("hits") == 0
    )
    return {
        "answer": text,
        "citations": state["citations"],
        "actions": state["actions"],
        "answerable": not only_empty_search,
    }


def _with_signatures(content: dict) -> dict:
    """Copy model content and keep every thoughtSignature Gemini sent."""
    copied = json.loads(json.dumps(content))
    for part in copied.get("parts") or []:
        if "functionCall" in part and not part.get("thoughtSignature"):
            part["thoughtSignature"] = "skip_thought_signature_validator"
    return copied


def _raw_text(content: dict) -> str:
    pieces = []
    for part in content.get("parts") or []:
        if part.get("text") and "functionCall" not in part:
            pieces.append(str(part["text"]))
    return "".join(pieces).strip()


def gemini_reply(
    message: str,
    *,
    k: int,
    search,
    opener,
    generate=None,
    language: str | None = None,
    actor_id: str | None = None,
    history: list[dict] | None = None,
) -> dict:
    key = os.environ.get("GEMINI_API_KEY")
    if not key and generate is None:
        raise ChatUnavailable("GEMINI_API_KEY is not set.")
    can_add = caller_can_add_devices(actor_id, opener=opener)
    body = {
        "systemInstruction": {"parts": [{"text": system_prompt(language, can_add)}]},
        "tools": [
            {
                "functionDeclarations": [
                    {
                        "name": "add_device",
                        "description": "Add a new catalog device to the inventory JSON list. Call only when the user asks to add a device and every field is known. If a field is missing, do not call this tool; ask the user for it.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "sku": {"type": "string"},
                                "name": {"type": "string"},
                                "manufacturer": {"type": "string"},
                                "family": {"type": "string"},
                                "form_factor": {"type": "string"},
                                "band": {"type": "string"},
                                "role": {"type": "string"},
                                "idf_use": {"type": "string"},
                                "notes": {"type": "string"},
                                "sources": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                                "inventory_count": {"type": "integer"},
                            },
                            "required": [
                                "sku",
                                "name",
                                "manufacturer",
                                "family",
                                "form_factor",
                                "band",
                                "role",
                                "idf_use",
                                "notes",
                                "sources",
                            ],
                        },
                    },
                    {
                        "name": "delete_device",
                        "description": "Delete one catalog device by SKU from the inventory JSON list and the ledger. Call only when the identified user asks to delete a device and the SKU is known.",
                        "parameters": {
                            "type": "object",
                            "properties": {"sku": {"type": "string"}},
                            "required": ["sku"],
                        },
                    },
                    {
                        "name": "set_inventory",
                        "description": "Set the catalog inventory count for one SKU. Call only when the identified user asks to set that count and both the SKU and the count are known.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "sku": {"type": "string"},
                                "inventory_count": {"type": "integer"},
                            },
                            "required": ["sku", "inventory_count"],
                        },
                    },
                    {
                        "name": "grant_add_devices",
                        "description": "Let one Telegram user id add devices. Call only when an admin asks to grant that permission.",
                        "parameters": {
                            "type": "object",
                            "properties": {"actor_id": {"type": "string"}},
                            "required": ["actor_id"],
                        },
                    },
                    {
                        "name": "list_catalog",
                        "description": "List catalog devices with each item's inventory count. Optional form_factor filters the list, for example handheld, manpack, or vehicular.",
                        "parameters": {
                            "type": "object",
                            "properties": {"form_factor": {"type": "string"}},
                        },
                    },
                    {
                        "name": "search_catalog",
                        "description": "Search the public PDF catalog for a device, band, role, or note.",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                            "required": ["query"],
                        },
                    },
                    {
                        "name": "lookup_device",
                        "description": "Read one catalog SKU, including its inventory count and training on-hand count.",
                        "parameters": {
                            "type": "object",
                            "properties": {"sku": {"type": "string"}},
                            "required": ["sku"],
                        },
                    },
                    {
                        "name": "record_handover",
                        "description": "Record a training receipt or issue. direction is received or issued. Call only when the user asks to receive or issue a device.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "sku": {"type": "string"},
                                "direction": {"type": "string"},
                                "quantity": {"type": "integer"},
                                "person": {"type": "string"},
                                "note": {"type": "string"},
                            },
                            "required": ["sku", "direction", "quantity", "person"],
                        },
                    },
                ]
            }
        ],
    }

    def live_generate(contents: list) -> dict:
        import urllib.error
        import urllib.request

        payload = dict(body)
        payload["contents"] = contents
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{chat_model()}:generateContent"
        )
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": key or "",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode()
            raise ChatUnavailable(f"Gemini chat failed: {detail}") from exc

    generate = generate or live_generate
    state = {"citations": [], "actions": []}
    contents: list = []
    for turn in history or []:
        role = "model" if turn.get("role") == "assistant" else "user"
        text = str(turn.get("content") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})
    contents.append({"role": "user", "parts": [{"text": message}]})
    for _ in range(5):
        try:
            payload = generate(contents)
        except ChatUnavailable:
            raise
        except Exception as exc:
            raise ChatUnavailable(f"Gemini chat failed: {exc}") from exc
        candidates = payload.get("candidates") or []
        if not candidates or not candidates[0].get("content"):
            raise ChatUnavailable("Gemini returned no answer.")
        content = candidates[0]["content"]
        calls = [
            part for part in content.get("parts") or [] if part.get("functionCall")
        ]
        if not calls:
            return _finish(_raw_text(content), state)
        response_parts = []
        for part in calls:
            call = part["functionCall"]
            raw_name = str(call.get("name") or "")
            result_text = run_tool(
                _call_name(raw_name),
                call.get("args") or {},
                k=k,
                search=search,
                opener=opener,
                state=state,
                actor_id=actor_id,
            )
            response_parts.append(
                {
                    "functionResponse": {
                        "name": raw_name,
                        "response": {"result": result_text},
                    }
                }
            )
        extend_with_tool_result(
            contents,
            _with_signatures(content),
            {"role": "user", "parts": response_parts},
        )
    raise ChatUnavailable("The assistant stopped before it answered.")


def assistant_reply(
    message: str,
    *,
    k: int = 4,
    search=search_pdfs,
    opener=None,
    step=None,
    language: str | None = None,
    actor_id: str | None = None,
    history: list[dict] | None = None,
) -> dict:
    import urllib.request

    live_opener = opener or urllib.request.urlopen
    if step is None:
        return gemini_reply(
            message,
            k=k,
            search=search,
            opener=live_opener,
            language=language,
            actor_id=actor_id,
            history=history,
        )

    def invoke(name: str, args: dict, state: dict) -> str:
        return run_tool(
            name,
            args,
            k=k,
            search=search,
            opener=live_opener,
            state=state,
            actor_id=actor_id,
        )

    return run_agent(message, step=step, invoke=invoke, history=history)
