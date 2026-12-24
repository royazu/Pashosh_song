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
        "Each catalog item has an inventory count. "
        "On-hand counts are a training ledger. "
        "Send /start to change language."
    ),
    "he": (
        "קטלוג האימון מוכן. אפשר לשאול על מכשיר, לבקש את רשימת הקטלוג, "
        "או לכתוב שקיבלתם או הנפקתם מכשיר. "
        "לכל פריט בקטלוג יש כמות מלאי. "
        "כמויות המלאי ביומן הן יומן אימון. "
        "שלחו /start כדי להחליף שפה."
    ),
}
NO_ANSWER = {
    "en": "The assistant did not answer.",
    "he": "העוזר לא ענה.",
}
IDENTIFIED = {
    "en": "You are identified as admin. You can add a device, delete a device, set an inventory count, or grant another Telegram user id permission to add devices.",
    "he": "זוהית כמנהל. אפשר להוסיף מכשיר, למחוק מכשיר, לקבוע כמות מלאי, או לתת למזהה טלגרם אחר הרשאה להוסיף מכשירים.",
}
IDENTIFY_FAILED = {
    "en": "Admin identification failed.",
    "he": "זיהוי המנהל נכשל.",
}
IDENTIFY_USAGE = {
    "en": "Send /identify admin and the admin secret. The secret is not sent to the assistant.",
    "he": "שלחו /identify admin ואת סוד המנהל. הסוד לא נשלח לעוזר.",
}
API_ERROR = {
    "en": {
        403: "That action is not allowed.",
        404: "The assistant could not find that record.",
        500: "The assistant failed with a server error.",
        503: "The assistant is unavailable right now.",
    },
    "he": {
        403: "הפעולה אינה מורשית.",
        404: "העוזר לא מצא את הרשומה.",
        500: "העוזר נכשל בשגיאת שרת.",
        503: "העוזר אינו זמין כרגע.",
    },
}
PORT_ERROR = {
    "en": "The assistant could not be reached. A required service port is not responding.",
    "he": "לא ניתן להגיע לעוזר. פורט של שירות נדרש אינו מגיב.",
}
OTHER_API_ERROR = {
    "en": "The assistant failed with an error.",
    "he": "העוזר נכשל בשגיאה.",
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


def api_error_message(exc: Exception, language: str) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        known = API_ERROR.get(language) or API_ERROR["en"]
        return known.get(exc.code) or OTHER_API_ERROR.get(language) or OTHER_API_ERROR["en"]
    if isinstance(exc, (urllib.error.URLError, TimeoutError, OSError)):
        return PORT_ERROR.get(language) or PORT_ERROR["en"]
    return OTHER_API_ERROR.get(language) or OTHER_API_ERROR["en"]


def _identify_secret(text: str) -> str:
    parts = text.split(None, 2)
    if len(parts) < 3 or parts[1].casefold() != "admin":
        return ""
    return parts[2].strip()


HISTORY_LIMIT = 16


def remember_turn(histories: dict, chat_id, user_text: str, answer: str) -> None:
    turns = list(histories.get(chat_id) or [])
    turns.append({"role": "user", "content": user_text})
    turns.append({"role": "assistant", "content": answer})
    histories[chat_id] = turns[-HISTORY_LIMIT:]


def handle_updates(
    updates: list[dict],
    *,
    ask,
    send,
    preferences: dict,
    answer_callback=None,
    identify=None,
    histories: dict | None = None,
) -> int | None:
    offset = None
    identify = identify or _identify_api
    histories = histories if histories is not None else {}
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
            histories.pop(chat_id, None)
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
        actor_id = str((message.get("from") or {}).get("id") or chat_id)
        if text.startswith("/whoami"):
            send(chat_id, actor_id)
            continue
        if text.casefold() in {"i am admin", "i'm admin", "אני מנהל", "אני admin"}:
            send(chat_id, IDENTIFY_USAGE[language])
            continue
        if text.startswith("/identify"):
            secret = _identify_secret(text)
            if not secret:
                send(chat_id, IDENTIFY_USAGE[language])
                continue
            try:
                identify(actor_id, secret)
            except urllib.error.HTTPError as exc:
                if exc.code == 403:
                    send(chat_id, IDENTIFY_FAILED[language])
                else:
                    send(chat_id, api_error_message(exc, language))
                continue
            except Exception as exc:
                send(chat_id, api_error_message(exc, language))
                continue
            send(chat_id, IDENTIFIED[language])
            continue
        history = list(histories.get(chat_id) or [])
        try:
            reply = ask(text, language, actor_id, history)
        except Exception as exc:
            send(chat_id, api_error_message(exc, language))
            continue
        answer = str(reply.get("answer") or NO_ANSWER[language])
        remember_turn(histories, chat_id, text, answer)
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
    histories: dict = {}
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
                histories=histories,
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


def _ask_api(text: str, language: str, actor_id: str, history: list | None = None) -> dict:
    base = os.environ.get("API_URL", "http://api:8080").rstrip("/")
    return post_json(
        f"{base}/v1/chat",
        {
            "message": text,
            "language": language,
            "actor_id": actor_id,
            "history": history or [],
        },
        timeout=60,
    )


def _identify_api(actor_id: str, secret: str) -> dict:
    base = os.environ.get("API_URL", "http://api:8080").rstrip("/")
    return post_json(
        f"{base}/v1/identify",
        {"actor_id": actor_id, "secret": secret},
        timeout=15,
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
