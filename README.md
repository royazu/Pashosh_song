# AI Business Assistant (Docker bootstrap)

Thin FastAPI health stubs and Compose wiring so `docker compose build` works. The LangChain agent, RAG ingest, and Telegram channel are **not** implemented in this slice.

Local folder after install:

`C:\Users\azoal\OneDrive - Technion\Desktop\ai-business-assistant`

## Images

| Service | Image | Listens | Notes |
| --- | --- | --- | --- |
| `channel` | custom (`python:3.11-slim`) | `0.0.0.0:8080` | `httpx` only (plus FastAPI/uvicorn for `/health`). No LangChain. Host port **8081**. |
| `api` | custom (`python:3.11-slim`) | `0.0.0.0:8080` | FastAPI health stub. Requirements already list LangChain, `chromadb` client, and `langchain-google-genai`. Host port **8080**. |
| `business-db` | custom (`python:3.11-slim`) | `0.0.0.0:8080` | FastAPI + SQLAlchemy + psycopg. No LangChain. Host port **8082**. |
| `ingest` | custom (`python:3.11-slim`) | CLI (exits) | Chroma client + text splitter + `google-genai`. No FastAPI. One-shot. |
| `postgres` | `postgres:16-alpine` | 5432 | In-cluster / Compose volume. |
| `chroma` | `chromadb/chroma` | 8000 | Official image. |
| `ollama` | `ollama/ollama` | 11434 | Optional Compose profile `local-llm` only. |

Internal DNS (Compose network): `channel` → `http://api:8080`, `api` → `http://chroma:8000` and `http://business-db:8080`, `business-db` → `postgres:5432`.

## Install onto the Desktop (Windows PowerShell)

From the folder that contains `install-to-desktop.ps1`:

```powershell
powershell -ExecutionPolicy Bypass -File .\install-to-desktop.ps1
```

The script writes this tree into the Desktop path above. It does **not** overwrite `devices.json` or `devices.sqlite` if those files already exist.

## Run

Requires Docker Desktop. In PowerShell:

```powershell
cd "C:\Users\azoal\OneDrive - Technion\Desktop\ai-business-assistant"
docker compose build
docker compose up --build
```

Optional local LLM container (not required; Gemini is the planned default):

```powershell
docker compose --profile local-llm up --build
```

Health checks (Windows):

```powershell
curl.exe http://127.0.0.1:8080/health
curl.exe http://127.0.0.1:8081/health
curl.exe http://127.0.0.1:8082/health
```

Interactive docs for the stubs: `http://127.0.0.1:8080/docs`, `http://127.0.0.1:8081/docs`, `http://127.0.0.1:8082/docs`.

`ingest` reads every `*.pdf` under `data/` (mounted at `/data`). Put catalog PDFs there, including `idf-technician-manual.pdf`. It chunks each page and, when `GEMINI_API_KEY` is set, embeds the chunks with Gemini `gemini-embedding-001` and upserts them into Chroma collection `comms-docs`. Without the key it still reads the PDFs, prints the chunk count, and does not write embeddings. `text-embedding-004` was shut down and returns 404; leave `EMBEDDING_MODEL` as `gemini-embedding-001`.

Copy `.env.example` to `.env` and set `GEMINI_API_KEY` before you expect search to return passages. Do not commit `.env`.

On the PC, from the `ingest` folder, the same job is:

```powershell
$env:DATA_DIR = "..\data"
python -m app.ingest
```

Re-run the container with:

```powershell
docker compose run --rm ingest
```

Ask the indexed catalog a question:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/v1/chat -ContentType "application/json" -Body (@{ message = "What band is published for the E-LynX PNR-1000?" } | ConvertTo-Json) | ConvertTo-Json -Depth 6
```

`/v1/chat` asks Gemini to choose a tool: list the catalog, search the PDF catalog, read the training on-hand count, record a receipt or issue, add a device, or grant permission to add devices. `CHAT_MODEL` defaults to `gemini-3.5-flash-lite`. Optional `language` is `he` or `en`.

`GET /health` on the API returns 503 unless Chroma has the `comms-docs` collection, the training ledger answers, and Gemini accepts the API key.

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/v1/chat -ContentType "application/json" -Body (@{ message = "How many ELB-ELYNX-PNR1000 are on hand in the training ledger?" } | ConvertTo-Json) | ConvertTo-Json -Depth 6
```

The Telegram channel polls for messages and calls that same chat endpoint. It stays idle until `TELEGRAM_BOT_TOKEN` is set in `.env`. Create the bot with @BotFather, put the token only in `.env`, then:

```powershell
docker compose up -d --build api channel
```

Message the bot yourself first. It cannot start a chat. `/start` asks for Hebrew or English, and later answers stay in that language until the next `/start`. Replies use Telegram HTML, so `**bold**` is shown as bold.

To add a device, set `ADMIN_SECRET` in `.env`, rebuild, then send `/identify admin` and that secret. The secret is checked by the ledger and is not sent to Gemini. After that, ask the bot to add a device. An admin can grant another Telegram user id permission to add devices. `/whoami` shows your Telegram user id. A device added this way is stored in the database. PDF search still reads the indexed manual.

`business-db` loads the 21 public catalog devices into Postgres. On-hand counts start at zero. A movement is a training receipt or issue, not a real stock figure.

```powershell
docker compose up -d --build business-db
Invoke-RestMethod http://127.0.0.1:8082/v1/devices/ELB-ELYNX-PNR1000 | ConvertTo-Json -Depth 6
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8082/v1/movements -ContentType "application/json" -Body (@{ sku = "ELB-ELYNX-PNR1000"; direction = "received"; quantity = 1; person = "training desk"; note = "dummy receipt" } | ConvertTo-Json) | ConvertTo-Json
```

Stop:

```powershell
docker compose down
```

## Layout

```
  docker-compose.yml
  .env.example
  .dockerignore
  README.md
  data/          # PDF files the RAG indexer reads
  channel/
  api/
  business-db/
  ingest/
```

One Dockerfile per custom service. Dependencies stay in that service’s `requirements.txt` — LangChain is not installed in `channel` or `business-db`.
