"""Dependency checks for the API health endpoint."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from app.chat import chat_model
from app.ledger import business_db_url
from app.rag import COLLECTION

_GEMINI_CACHE: dict[str, float | str] = {"until": 0.0, "detail": ""}


def check_chroma() -> None:
    import chromadb

    host = os.environ.get("CHROMA_HOST", "chroma")
    port = int(os.environ.get("CHROMA_PORT", "8000"))
    client = chromadb.HttpClient(host=host, port=port)
    client.heartbeat()
    client.get_collection(COLLECTION)


def check_ledger(*, opener=urllib.request.urlopen) -> None:
    request = urllib.request.Request(
        f"{business_db_url()}/health",
        headers={"Accept": "application/json"},
        method="GET",
    )
    with opener(request, timeout=3) as response:
        body = json.loads(response.read().decode() or "{}")
    if body.get("status") != "ok":
        raise RuntimeError("Training ledger is not ready.")


def check_gemini(*, opener=urllib.request.urlopen, now=time.time) -> None:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set.")
    current = now()
    cached_until = float(_GEMINI_CACHE["until"])
    if current < cached_until:
        detail = str(_GEMINI_CACHE["detail"])
        if detail:
            raise RuntimeError(detail)
        return
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{chat_model()}"
    )
    request = urllib.request.Request(
        url,
        headers={"x-goog-api-key": key, "Accept": "application/json"},
        method="GET",
    )
    try:
        with opener(request, timeout=3) as response:
            response.read()
    except Exception as exc:
        detail = "Gemini is not reachable."
        _GEMINI_CACHE["until"] = current + 30
        _GEMINI_CACHE["detail"] = detail
        raise RuntimeError(detail) from exc
    _GEMINI_CACHE["until"] = current + 30
    _GEMINI_CACHE["detail"] = ""


def readiness(
    *,
    chroma=check_chroma,
    ledger=check_ledger,
    gemini=check_gemini,
) -> dict:
    checks = {}
    failed = False
    for name, probe in (("chroma", chroma), ("ledger", ledger), ("gemini", gemini)):
        try:
            probe()
        except Exception as exc:
            checks[name] = str(exc) or "unavailable"
            failed = True
        else:
            checks[name] = "ok"
    return {
        "status": "unavailable" if failed else "ok",
        "service": "api",
        "checks": checks,
    }
