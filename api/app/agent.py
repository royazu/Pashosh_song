"""Tool-calling assistant for the catalog and the training ledger.

The model chooses search_catalog, lookup_device, or record_handover.
Ledger counts are training figures, not real inventory.
"""

from __future__ import annotations

import json
import os

from app.chat import NOT_IN_CATALOG, ChatUnavailable, chat_model, passages_block
from app.ledger import lookup_device, record_handover
from app.rag import search_pdfs

AGENT_SYSTEM = """You are a training assistant for a public communications-equipment catalog.
You decide which tool to call.
Use search_catalog for what a device is, its published band, role, or notes.
Use lookup_device for the training on-hand count of one SKU such as ELB-ELYNX-PNR1000.
If the user names a device but not its SKU, search_catalog first and read the SKU from the passage.
Use record_handover only when the user asks to receive or issue a device.
direction is received or issued. person is the name they gave, or "training desk" if they gave none.
On-hand counts are a training ledger, not real inventory. Prices in the catalog are not real.
Never invent a band, price, quantity, or procedure.
If a tool says a fact is missing, say it is not in the public catalog.
When you use a search passage, cite the file and page.
Reply in the language of the user, Hebrew or English."""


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


def _tool_args(raw: object) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    return {}


def extend_with_tool_result(contents: list, model_content, tool_content) -> list:
    """Keep the model's tool-call content, including its thought signature."""
    contents.append(model_content)
    contents.append(tool_content)
    return contents


def _call_name(name: str) -> str:
    return name.split(":")[-1]


def _call_args(call) -> dict:
    raw = getattr(call, "args", None)
    if raw is None and isinstance(call, dict):
        raw = call.get("args")
    if hasattr(raw, "items"):
        return {key: value for key, value in raw.items()}
    return _tool_args(raw)


def _response_text(response) -> str:
    try:
        text = response.text
    except Exception:
        text = ""
    if text:
        return str(text).strip()
    parts = []
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return ""
    for part in getattr(candidates[0].content, "parts", None) or []:
        piece = getattr(part, "text", None)
        if piece:
            parts.append(piece)
    return "".join(parts).strip()


def _function_calls(response) -> list:
    calls = getattr(response, "function_calls", None)
    if calls:
        return list(calls)
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return []
    found = []
    for part in getattr(candidates[0].content, "parts", None) or []:
        call = getattr(part, "function_call", None)
        if call:
            found.append(call)
    return found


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


def gemini_reply(message: str, *, k: int, search, opener, generate=None) -> dict:
    key = os.environ.get("GEMINI_API_KEY")
    if not key and generate is None:
        raise ChatUnavailable("GEMINI_API_KEY is not set.")
    from google.genai import types

    declarations = [
        types.FunctionDeclaration(
            name="search_catalog",
            description="Search the public PDF catalog for a device, band, role, or note.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        ),
        types.FunctionDeclaration(
            name="lookup_device",
            description="Read the training on-hand count for one catalog SKU. The count is not real inventory.",
            parameters={
                "type": "object",
                "properties": {"sku": {"type": "string"}},
                "required": ["sku"],
            },
        ),
        types.FunctionDeclaration(
            name="record_handover",
            description="Record a training receipt or issue. direction is received or issued. Call only when the user asks to receive or issue a device.",
            parameters={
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
        ),
    ]
    config = types.GenerateContentConfig(
        tools=[types.Tool(function_declarations=declarations)],
        system_instruction=AGENT_SYSTEM,
    )
    if generate is None:
        from google import genai

        client = genai.Client(api_key=key)

        def generate(contents):
            return client.models.generate_content(
                model=chat_model(),
                contents=contents,
                config=config,
            )

    state = {"citations": [], "actions": []}
    contents: list = [
        types.Content(role="user", parts=[types.Part(text=message)]),
    ]
    for _ in range(5):
        try:
            response = generate(contents)
        except ChatUnavailable:
            raise
        except Exception as exc:
            raise ChatUnavailable(f"Gemini chat failed: {exc}") from exc
        calls = _function_calls(response)
        if not calls:
            return _finish(_response_text(response), state)
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            raise ChatUnavailable("Gemini returned a tool call without content.")
        response_parts = []
        for call in calls:
            raw_name = str(getattr(call, "name", "") or "")
            result_text = dispatch(
                _call_name(raw_name),
                _call_args(call),
                k=k,
                search=search,
                opener=opener,
                state=state,
            )
            if hasattr(types.Part, "from_function_response"):
                response_parts.append(
                    types.Part.from_function_response(
                        name=raw_name,
                        response={"result": result_text},
                    )
                )
            else:
                response_parts.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            name=raw_name,
                            response={"result": result_text},
                        )
                    )
                )
        extend_with_tool_result(
            contents,
            candidates[0].content,
            types.Content(role="tool", parts=response_parts),
        )
    raise ChatUnavailable("The assistant stopped before it answered.")


def assistant_reply(
    message: str,
    *,
    k: int = 4,
    search=search_pdfs,
    opener=None,
    step=None,
) -> dict:
    import urllib.request

    live_opener = opener or urllib.request.urlopen
    if step is None:
        return gemini_reply(message, k=k, search=search, opener=live_opener)

    def invoke(name: str, args: dict, state: dict) -> str:
        return dispatch(name, args, k=k, search=search, opener=live_opener, state=state)

    return run_agent(message, step=step, invoke=invoke)
