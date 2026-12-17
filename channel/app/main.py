import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.telegram import poll_forever


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop = threading.Event()
    thread = threading.Thread(target=poll_forever, args=(stop,), daemon=True)
    thread.start()
    yield
    stop.set()


app = FastAPI(title="channel", version="0.1.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "channel"}
