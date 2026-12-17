from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="api", version="0.0.0")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    k: int = Field(default=4, ge=1, le=8)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "api"}


@app.post("/v1/search")
def search(body: SearchRequest) -> dict:
    from app.rag import MissingApiKey, search_pdfs

    try:
        return search_pdfs(body.query, k=body.k)
    except MissingApiKey as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
