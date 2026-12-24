"""Retrieve chunks that were indexed from PDF files."""

from __future__ import annotations

import os

COLLECTION = "comms-docs"
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-001"
RETIRED_EMBEDDING_MODELS = {"text-embedding-004", "embedding-001"}


def embedding_model() -> str:
    """Return the Gemini embedding model, replacing ones Google no longer serves."""
    raw = os.environ.get("EMBEDDING_MODEL", "").strip()
    if raw.startswith("models/"):
        raw = raw[len("models/") :]
    if not raw or raw in RETIRED_EMBEDDING_MODELS:
        return DEFAULT_EMBEDDING_MODEL
    return raw


class MissingApiKey(RuntimeError):
    pass


def embed_query(text: str) -> list[float]:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise MissingApiKey(
            "GEMINI_API_KEY is not set. PDF retrieval needs the same Gemini key as ingest."
        )
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=key)
    model = embedding_model()
    response = client.models.embed_content(
        model=model,
        contents=[text],
        config=types.EmbedContentConfig(task_type="RETRIEVAL_QUERY"),
    )
    return list(response.embeddings[0].values)


def search_pdfs(query: str, *, k: int = 4) -> dict:
    vector = embed_query(query)
    import chromadb

    host = os.environ.get("CHROMA_HOST", "chroma")
    port = int(os.environ.get("CHROMA_PORT", "8000"))
    client = chromadb.HttpClient(host=host, port=port)
    collection = client.get_collection(COLLECTION)
    found = collection.query(query_embeddings=[vector], n_results=k)
    documents = (found.get("documents") or [[]])[0]
    metadatas = (found.get("metadatas") or [[]])[0]
    hits = []
    for text, meta in zip(documents, metadatas):
        meta = meta or {}
        hits.append(
            {
                "text": text,
                "source": meta.get("source", ""),
                "page": meta.get("page", 0),
                "headings": meta.get("headings", ""),
            }
        )
    if not hits:
        return {
            "hits": [],
            "answerable": False,
            "message": "The PDF catalog does not contain a matching passage.",
        }
    return {"hits": hits, "answerable": True, "message": ""}
