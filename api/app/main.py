from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

app = FastAPI(title="api", version="0.0.0")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    k: int = Field(default=4, ge=1, le=8)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    k: int = Field(default=4, ge=1, le=8)
    language: Literal["he", "en"] | None = None


@app.get("/health")
def health() -> dict:
    from app.ready import readiness

    report = readiness()
    if report["status"] != "ok":
        return JSONResponse(status_code=503, content=report)
    return report


@app.post("/v1/search")
def search(body: SearchRequest) -> dict:
    from app.rag import MissingApiKey, search_pdfs

    try:
        return search_pdfs(body.query, k=body.k)
    except MissingApiKey as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/v1/chat")
def chat(body: ChatRequest) -> dict:
    from app.chat import ChatUnavailable
    from app.agent import assistant_reply
    from app.rag import MissingApiKey

    try:
        return assistant_reply(body.message, k=body.k, language=body.language)
    except MissingApiKey as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ChatUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
