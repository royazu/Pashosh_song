from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

app = FastAPI(title="api", version="0.0.0")


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    k: int = Field(default=4, ge=1, le=8)


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    k: int = Field(default=4, ge=1, le=8)
    language: Literal["he", "en"] | None = None
    actor_id: str | None = Field(default=None, max_length=64)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


class IdentifyRequest(BaseModel):
    actor_id: str = Field(min_length=1, max_length=64)
    secret: str = Field(min_length=1, max_length=200)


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
    except Exception as exc:
        raise HTTPException(status_code=503, detail="PDF search failed.") from exc


@app.post("/v1/chat")
def chat(body: ChatRequest) -> dict:
    from app.chat import ChatUnavailable
    from app.agent import assistant_reply
    from app.rag import MissingApiKey

    try:
        return assistant_reply(
            body.message,
            k=body.k,
            language=body.language,
            actor_id=body.actor_id,
            history=[turn.model_dump() for turn in body.history],
        )
    except MissingApiKey as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ChatUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Chat failed.") from exc


@app.post("/v1/identify")
def identify(body: IdentifyRequest) -> dict:
    from app.ledger import identify_admin

    try:
        result = identify_admin(body.actor_id, body.secret)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Admin identification failed.") from exc
    if not result.get("ok"):
        status = int(result.get("status") or 403)
        if status == 403:
            raise HTTPException(status_code=403, detail="Admin identification failed.")
        raise HTTPException(status_code=503, detail="Admin identification failed.")
    return result["body"]
