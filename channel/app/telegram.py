"""Telegram polling. The bot replies only after someone messages it."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

LANGUAGE_PROMPT = (
    "Choose a language.\n"
    "בחרו שפה.\n\n"
    "English or עברית"
)
LANGUAGE_BUTTONS = {
    "inline_keyboard": [
        [
            {"text": "English", "callback_data": "lang:en"},
            {"text": "עברית", "callback_data": "lang:he"},
        ]
    ]
}
READY = {
    "en": (
        "Training catalog is ready. Ask about a device, list the catalog, "
        "or say that you received or issued one. "
        "On-hand counts are a training ledger, not real inventory. "
        "Send /start to change language."
    ),
    "he": (
        "קטלוג האימון מוכן. אפשר לשאול על מכשיר, לבקש את רשימת הקטלוג, "
        "או לכתוב שקיבלתם או הנפקתם מכשיר. "
        "כמויות המלאי הן יומן אימון, לא מלאי אמיתי. "
        "שלחו /start כדי להחליף שפה."
    ),
}
NO_ANSWER = {
    "en": "The assistant did not answer.",
    "he": "העוזר לא ענה.",
}

_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)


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


def telegram_html(text: str) -> str:
    """Escape text and turn **bold** into Telegram HTML bold."""
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    rendered = _BOLD.sub(r"<b>\1</b>", escaped)
    return rendered.replace("**", "")


def plain_text(text: str) -> str:
    return text.replace("**", "")


def chosen_language(text: str) -> str | None:
    folded = text.strip().casefold()
    if folded in {"english", "en", "אנגלית"}:
        return "en"
    if folded in {"hebrew", "he", "עברית"}:
        return "he"
    return None


def handle_updates(
    updates: list[dict],
    *,
    ask,
    send,
    preferences: dict,
    answer_callback=None,
) -> int | None:
    offset = None
    for update in updates:
        offset = int(update["update_id"]) + 1
        callback = update.get("callback_query")
        if callback:
            _handle_callback(callback, send=send, preferences=preferences, answer_callback=answer_callback)
            continue
        message = update.get("message") or update.get("edited_message") or {}
        text = str(message.get("text") or "").strip()
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None or not text:
            continue
        if text.startswith("/start"):
            preferences.pop(chat_id, None)
            send(chat_id, LANGUAGE_PROMPT, LANGUAGE_BUTTONS)
            continue
        language = chosen_language(text)
        if language and chat_id not in preferences:
            preferences[chat_id] = language
            send(chat_id, READY[language])
            continue
        if chat_id not in preferences:
            send(chat_id, LANGUAGE_PROMPT, LANGUAGE_BUTTONS)
            continue
        language = preferences[chat_id]
        reply = ask(text, language)
        answer = str(reply.get("answer") or NO_ANSWER[language])
        send(chat_id, answer[:4000])
    return offset


def _handle_callback(callback: dict, *, send, preferences: dict, answer_callback) -> None:
    data = str(callback.get("data") or "")
    message = callback.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    callback_id = callback.get("id")
    if answer_callback and callback_id:
        answer_callback(callback_id)
    if chat_id is None or not data.startswith("lang:"):
        return
    language = data.split(":", 1)[1]
    if language not in READY:
        return
    preferences[chat_id] = language
    send(chat_id, READY[language])


def poll_forever(stop, *, ask=None, send=None, fetch=None) -> None:
    announced = False
    offset = None
    preferences: dict = {}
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
                send=send or (lambda chat_id, text, reply_markup=None: _send(token, chat_id, text, reply_markup)),
                preferences=preferences,
                answer_callback=lambda callback_id: _answer_callback(token, callback_id),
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


def _ask_api(text: str, language: str) -> dict:
    base = os.environ.get("API_URL", "http://api:8080").rstrip("/")
    return post_json(
        f"{base}/v1/chat",
        {"message": text, "language": language},
        timeout=60,
    )


def _send(token: str, chat_id: int, text: str, reply_markup: dict | None = None) -> None:
    payload = {
        "chat_id": chat_id,
        "text": telegram_html(text)[:4000],
        "parse_mode": "HTML",
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        post_json(f"https://api.telegram.org/bot{token}/sendMessage", payload)
    except urllib.error.HTTPError:
        fallback = {"chat_id": chat_id, "text": plain_text(text)[:4000]}
        if reply_markup:
            fallback["reply_markup"] = reply_markup
        post_json(f"https://api.telegram.org/bot{token}/sendMessage", fallback)


def _answer_callback(token: str, callback_id: str) -> None:
    post_json(
        f"https://api.telegram.org/bot{token}/answerCallbackQuery",
        {"callback_query_id": callback_id},
    )
