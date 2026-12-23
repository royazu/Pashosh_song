"""Index PDF files from DATA_DIR into Chroma.

Text comes only from the PDF document items. Embeddings are Gemini `gemini-embedding-001`
when GEMINI_API_KEY is set. Without that key the PDFs are still read and
counted, and nothing is written to Chroma.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

from app.pdf_docs import chunk_pdf, list_pdfs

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


def data_dir() -> Path:
    raw = os.environ.get("DATA_DIR")
    if raw:
        return Path(raw)
    for candidate in (Path("/data"), Path("data"), Path("../data")):
        if candidate.is_dir():
            return candidate
    return Path("data")


def chunk_id(source: str, page: int, text: str) -> str:
    digest = hashlib.sha256(f"{source}\n{page}\n{text}".encode()).hexdigest()
    return digest[:32]


def embed_texts(texts: list[str], *, task_type: str) -> list[list[float]]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    model = embedding_model()
    vectors: list[list[float]] = []
    batch_size = 32
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        response = client.models.embed_content(
            model=model,
            contents=batch,
            config=types.EmbedContentConfig(task_type=task_type),
        )
        vectors.extend(item.values for item in response.embeddings)
    return vectors


def chroma_client():
    import chromadb

    host = os.environ.get("CHROMA_HOST", "chroma")
    port = int(os.environ.get("CHROMA_PORT", "8000"))
    client = chromadb.HttpClient(host=host, port=port)
    client.heartbeat()
    return client


def upsert(chunks: list[dict[str, str | int]], vectors: list[list[float]]) -> None:
    client = chroma_client()
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    collection = client.get_or_create_collection(
        name=COLLECTION,
        metadata={"hnsw:space": "cosine"},
    )
    ids = [
        chunk_id(str(chunk["source"]), int(chunk["page"]), str(chunk["text"]))
        for chunk in chunks
    ]
    step = 100
    for start in range(0, len(chunks), step):
        batch = chunks[start : start + step]
        collection.upsert(
            ids=ids[start : start + step],
            documents=[str(chunk["text"]) for chunk in batch],
            metadatas=[
                {
                    "source": str(chunk["source"]),
                    "page": int(chunk["page"]),
                    "headings": str(chunk.get("headings") or ""),
                    "split_method": str(chunk.get("split_method") or ""),
                }
                for chunk in batch
            ],
            embeddings=vectors[start : start + step],
        )


def load_chunks(root: Path) -> tuple[list[Path], list[dict[str, str | int]]]:
    pdfs = list_pdfs(root)
    chunks: list[dict[str, str | int]] = []
    for pdf in pdfs:
        chunks.extend(chunk_pdf(pdf))
    return pdfs, chunks


def main() -> int:
    root = data_dir()
    pdfs, chunks = load_chunks(root)
    if not pdfs:
        print(f"no PDF files under {root}")
        return 1
    print(f"read {len(pdfs)} pdf file(s), {len(chunks)} chunks, from {root}")
    for pdf in pdfs:
        print(f"  {pdf.name}")
    if not os.environ.get("GEMINI_API_KEY"):
        print(
            "GEMINI_API_KEY is not set. PDFs were read and were not embedded. "
            "Set the key, then run ingest again."
        )
        return 0
    if not chunks:
        print("PDFs had no extractable text")
        return 1
    try:
        chroma_client()
    except Exception as exc:
        print(f"Chroma is not reachable: {exc}")
        return 1
    model = embedding_model()
    requested = os.environ.get("EMBEDDING_MODEL", "").strip()
    if requested and requested not in {model, f"models/{model}"}:
        print(f"{requested} is no longer served by Gemini. Using {model}.")
    print(f"embedding with {model}")
    vectors = embed_texts(
        [str(chunk["text"]) for chunk in chunks],
        task_type="RETRIEVAL_DOCUMENT",
    )
    upsert(chunks, vectors)
    print(f"upserted {len(chunks)} chunks into Chroma collection {COLLECTION}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
