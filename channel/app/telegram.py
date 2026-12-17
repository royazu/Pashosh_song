"""Telegram polling. The bot replies only after someone messages it."""

from __future__ import annotations

import json
import os
import urllib.request

WELCOME = (
    "Training catalog is ready. Ask about a device, or say that you received or issued one. "
    "On-hand counts are a training ledger, not real inventory."
)


def post_json(url: str, payload: dict, *, timeout: float = 30, opener=urllib.request.urlopen) -> dict:
    data = json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener(request, timeout=timeout) as response:
        return json.loads(response.read().decode() or "{}")


def handle_updates(updates: list[dict], *, ask, send) -> int | None:
    offset = None
    for update in updates:
        offset = int(update["update_id"]) + 1
        message = update.get("message") or update.get("edited_message") or {}
        text = str(message.get("text") or "").strip()
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None or not text:
            continue
        if text.startswith("/start"):
            send(chat_id, WELCOME)
            continue
        reply = ask(text)
        answer = str(reply.get("answer") or "The assistant did not answer.")
        send(chat_id, answer[:4000])
    return offset


def poll_forever(stop, *, ask=None, send=None, fetch=None) -> None:
    announced = False
    offset = None
    while not stop.is_set():
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            if not announced:
                print("TELEGRAM_BOT_TOKEN is not set. The channel stays idle until it is.")
                announced = True
            stop.wait(5)
            continue
        announced = False
        try:
            updates = (fetch or _fetch)(token, offset)
            next_offset = handle_updates(
                updates,
                ask=ask or _ask_api,
                send=send or (lambda chat_id, text: _send(token, chat_id, text)),
            )
            if next_offset is not None:
                offset = next_offset
        except Exception as exc:
            print(f"Telegram poll failed: {exc}")
            stop.wait(3)
            continue
        stop.wait(1)


def _fetch(token: str, offset: int | None) -> list[dict]:
    payload: dict = {"timeout": 0}
    if offset is not None:
        payload["offset"] = offset
    body = post_json(f"https://api.telegram.org/bot{token}/getUpdates", payload)
    if not body.get("ok"):
        raise RuntimeError("Telegram getUpdates was rejected.")
    return list(body.get("result") or [])


def _ask_api(text: str) -> dict:
    base = os.environ.get("API_URL", "http://api:8080").rstrip("/")
    return post_json(f"{base}/v1/chat", {"message": text}, timeout=60)


def _send(token: str, chat_id: int, text: str) -> None:
    post_json(
        f"https://api.telegram.org/bot{token}/sendMessage",
        {"chat_id": chat_id, "text": text},
    )
