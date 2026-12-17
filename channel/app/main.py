from fastapi import FastAPI

app = FastAPI(title="channel", version="0.0.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "channel"}
