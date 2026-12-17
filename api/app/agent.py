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


def gemini_step(history: list[dict]):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ChatUnavailable("GEMINI_API_KEY is not set.")
    from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
    from langchain_core.tools import tool
    from langchain_google_genai import ChatGoogleGenerativeAI

    @tool
    def search_catalog(query: str) -> str:
        """Search the public PDF catalog for a device, band, role, or note."""
        return query

    @tool
    def lookup_device(sku: str) -> str:
        """Read the training on-hand count for one catalog SKU. The count is not real inventory."""
        return sku

    @tool
    def record_handover(
        sku: str, direction: str, quantity: int, person: str, note: str = ""
    ) -> str:
        """Record a training receipt or issue. direction is received or issued. Call only when the user asks to receive or issue a device."""
        return sku

    llm = ChatGoogleGenerativeAI(model=chat_model(), google_api_key=key).bind_tools(
        [search_catalog, lookup_device, record_handover]
    )
    messages = [SystemMessage(content=AGENT_SYSTEM)]
    for item in history:
        if item["role"] == "user":
            messages.append(HumanMessage(content=item["content"]))
        elif item["role"] == "assistant":
            messages.append(item["message"])
        elif item["role"] == "tool":
            messages.append(ToolMessage(content=item["content"], tool_call_id=item["id"]))
    try:
        ai = llm.invoke(messages)
    except Exception as exc:
        raise ChatUnavailable(f"Gemini chat failed: {exc}") from exc
    calls = []
    for call in getattr(ai, "tool_calls", None) or []:
        calls.append(
            {
                "name": call["name"],
                "args": _tool_args(call.get("args")),
                "id": call.get("id") or call["name"],
            }
        )
    if calls:
        return {"type": "tool", "calls": calls, "message": ai}
    from app.chat import _message_text

    return {"type": "final", "text": _message_text(ai.content)}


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

    def invoke(name: str, args: dict, state: dict) -> str:
        return dispatch(name, args, k=k, search=search, opener=live_opener, state=state)

    def live_step(history: list[dict]) -> dict:
        return gemini_step(history)

    return run_agent(message, step=step or live_step, invoke=invoke)
