"""Answer a question from PDF passages already stored in Chroma.

The model may only use the retrieved pages. It does not invent catalog fields.
"""

from __future__ import annotations

import os

from app.rag import search_pdfs

DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite"
NOT_IN_CATALOG = "The PDF catalog does not contain a matching passage."

SYSTEM = """You answer from a public communications-equipment training catalog.
Use only the passages below. Cite the source file and page for each fact you use.
If a fact is not in those passages, say it is not in the public catalog.
Do not invent bands, prices, quantities, encryption, or procedures.
Prices and quantities printed in the catalog are not real.
Reply in the language of the question, Hebrew or English.
A passage about a different model is not an answer for the model that was asked."""


class ChatUnavailable(RuntimeError):
    pass


def chat_model() -> str:
    raw = os.environ.get("CHAT_MODEL", "").strip()
    if raw.startswith("models/"):
        raw = raw[len("models/") :]
    return raw or DEFAULT_CHAT_MODEL


def passages_block(question: str, hits: list[dict]) -> str:
    blocks = []
    for hit in hits:
        blocks.append(
            f"Source: {hit.get('source', '')} page {hit.get('page', '')}"
            + (f" heading {hit.get('headings')}" if hit.get("headings") else "")
            + f"\n{hit.get('text', '')}"
        )
    joined = "\n\n".join(blocks)
    return f"Question:\n{question}\n\nPassages:\n{joined}"


def complete_with_gemini(question: str, hits: list[dict]) -> str:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ChatUnavailable("GEMINI_API_KEY is not set.")
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_google_genai import ChatGoogleGenerativeAI

    llm = ChatGoogleGenerativeAI(model=chat_model(), google_api_key=key)
    try:
        response = llm.invoke(
            [
                SystemMessage(content=SYSTEM),
                HumanMessage(content=passages_block(question, hits)),
            ]
        )
    except Exception as exc:
        raise ChatUnavailable(f"Gemini chat failed: {exc}") from exc
    return _message_text(response.content).strip()


def _message_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type", "text") == "text":
                parts.append(str(part.get("text", "")))
        return "".join(parts)
    return str(content)


def answer_question(
    message: str,
    *,
    k: int = 4,
    search=search_pdfs,
    complete=complete_with_gemini,
) -> dict:
    found = search(message, k=k)
    hits = list(found.get("hits") or [])
    if not hits:
        return {
            "answer": found.get("message") or NOT_IN_CATALOG,
            "citations": [],
            "answerable": False,
        }
    text = complete(message, hits)
    if not text:
        raise ChatUnavailable("Gemini returned an empty answer.")
    return {
        "answer": text,
        "citations": [
            {"source": hit.get("source", ""), "page": hit.get("page", 0)} for hit in hits
        ],
        "answerable": True,
    }
