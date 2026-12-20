"""Tool-calling assistant for the catalog and the training ledger.

The model chooses list_catalog, search_catalog, lookup_device, or record_handover.
Ledger counts are training figures, not real inventory.
"""

from __future__ import annotations

import json
import os

from app.chat import NOT_IN_CATALOG, ChatUnavailable, chat_model, passages_block
from app.ledger import list_catalog, lookup_device, record_handover
from app.rag import search_pdfs

AGENT_SYSTEM = """You are a training assistant for a public communications-equipment catalog.
You decide which tool to call.
Use list_catalog when the user asks which devices are in the catalog, or asks for a list by form factor.
Use search_catalog for what a device is, its published band, role, or notes.
Use lookup_device for the training on-hand count of one SKU such as ELB-ELYNX-PNR1000.
If the user names a device but not its SKU, search_catalog first and read the SKU from the passage.
Use record_handover only when the user asks to receive or issue a device.
direction is received or issued. person is the name they gave, or "training desk" if they gave none.
On-hand counts are a training ledger, not real inventory. Prices in the catalog are not real.
Never invent a band, price, quantity, or procedure.
If a tool says a fact is missing, say it is not in the public catalog.
When you use a search passage, cite the file and page.
Reply in the language of the user, Hebrew or English.
You may use **double asterisks** for a short bold label. Do not use other Markdown."""


def system_prompt(language: str | None) -> str:
    if language == "he":
        return AGENT_SYSTEM + "\nThe user chose Hebrew. Reply in Hebrew."
    if language == "en":
        return AGENT_SYSTEM + "\nThe user chose English. Reply in English."
    return AGENT_SYSTEM


def _whole_number(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("quantity must be a whole number.")
    number = int(value)
    if number < 1:
        raise ValueError("quantity must be at least 1.")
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
            f"{device.get('form_factor')} | band: {device.get('band')}"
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
        f"Training on hand: {body['on_hand']}. This count is not real inventory."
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


def dispatch(name: str, args: dict, *, k: int, search, opener, state: dict) -> str:
    if name == "list_catalog":
        return perform_list(str(args.get("form_factor") or ""), opener=opener, state=state)
    if name == "search_catalog":
        return perform_search(str(args.get("query") or ""), k=k, search=search, state=state)
    if name == "lookup_device":
        return perform_lookup(str(args.get("sku") or ""), opener=opener, state=state)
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


def run_agent(message: str, *, step, invoke) -> dict:
    history: list[dict] = [{"role": "user", "content": message}]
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
            result = invoke(call["name"], call.get("args") or {}, state)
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
) -> dict:
    key = os.environ.get("GEMINI_API_KEY")
    if not key and generate is None:
        raise ChatUnavailable("GEMINI_API_KEY is not set.")
    body = {
        "systemInstruction": {"parts": [{"text": system_prompt(language)}]},
        "tools": [
            {
                "functionDeclarations": [
                    {
                        "name": "list_catalog",
                        "description": "List catalog devices. Optional form_factor filters the list, for example handheld, manpack, or vehicular.",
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
                        "description": "Read the training on-hand count for one catalog SKU. The count is not real inventory.",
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
    contents: list = [{"role": "user", "parts": [{"text": message}]}]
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
            result_text = dispatch(
                _call_name(raw_name),
                call.get("args") or {},
                k=k,
                search=search,
                opener=opener,
                state=state,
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
) -> dict:
    import urllib.request

    live_opener = opener or urllib.request.urlopen
    if step is None:
        return gemini_reply(
            message, k=k, search=search, opener=live_opener, language=language
        )

    def invoke(name: str, args: dict, state: dict) -> str:
        return dispatch(name, args, k=k, search=search, opener=live_opener, state=state)

    return run_agent(message, step=step, invoke=invoke)
