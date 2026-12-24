# AI Business Assistant

Training assistant for a public communications-equipment catalog. Telegram is the user channel. The API lets Gemini choose a tool. Catalog facts come from the indexed PDF. Device records, training counts, and add-device permissions live in Postgres.

Chat model: `gemini-3.5-flash-lite`. Embedding model: `gemini-embedding-001`.

Local folder:

`C:\Users\azoal\OneDrive - Technion\Desktop\ai-business-assistant`

## Architecture

```
Telegram user
    -> channel
        -> api
            -> Gemini, for chat and tool choice
            -> chroma, for PDF search
            -> business-db
                -> postgres
ingest reads data/*.pdf with Docling, splits tables and sentences, and writes chroma
```

| Service | Role | Host port |
| --- | --- | --- |
| `channel` | Telegram polling and replies | 8081 |
| `api` | Search, chat, identify, and health | 8080 |
| `business-db` | Catalog, training ledger, and operators | 8082 |
| `postgres` | Devices, movements, and operators | 5432 |
| `chroma` | PDF chunk vectors in collection `comms-docs` | 8000 |
| `ingest` | One-shot PDF indexer | none |
| `ollama` | Optional profile `local-llm`. Chat does not use it. | 11434 |

Internal addresses: `channel` calls `http://api:8080`. `api` calls `http://chroma:8000` and `http://business-db:8080`. `business-db` calls `postgres:5432`.

`/v1/chat` lets Gemini choose one of these tools:

| Tool | What it does |
| --- | --- |
| `list_catalog` | Lists catalog devices and each item's inventory count, optionally by form factor |
| `search_catalog` | Searches the indexed PDF |
| `lookup_device` | Reads one SKU, its inventory count, and its training on-hand count |
| `record_handover` | Records a training receipt or issue |
| `add_device` | Adds a device to `devices.json` after every catalog field is known |
| `delete_device` | Removes a catalog device from `devices.json` and Postgres |
| `set_inventory` | Sets the stored inventory count for one catalog SKU |
| `grant_add_devices` | Lets an admin grant another Telegram user permission to add devices |

Each catalog item has an `inventory_count` in `business-db/app/devices.json`. Training on-hand counts still come from receipts and issues. Prices in the catalog are not real. A device added through the bot is appended to `devices.json` and loaded into Postgres. A deleted device is removed from both. PDF search still reads only the indexed manual.

## Images

| Service | Image | Notes |
| --- | --- | --- |
| `channel` | custom (`python:3.11-slim`) | Telegram polling. No LangChain. |
| `api` | custom (`python:3.11-slim`) | FastAPI, Chroma client, and Gemini. |
| `business-db` | custom (`python:3.11-slim`) | FastAPI, SQLAlchemy, and psycopg. |
| `ingest` | custom (`python:3.11-slim`) | Docling PDF reader, table and sentence splitter, and Gemini embeddings. |
| `postgres` | `postgres:16-alpine` | Compose volume `postgres-data`. |
| `chroma` | `chromadb/chroma` | Compose volume `chroma-data`. |

## Run

Requires Docker. Copy `.env.example` to `.env` and set `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `ADMIN_SECRET`. Do not commit `.env`.

```powershell
cd "C:\Users\azoal\OneDrive - Technion\Desktop\ai-business-assistant"
docker compose up -d --build
docker compose run --rm ingest
```

Host ports bind to `127.0.0.1` only. Telegram polling does not need a public inbound port.

Ingest converts each PDF with Docling, with table structure on and OCR off. HybridChunker then groups document items. A table line is split on `". "`. Text under 50 tokens stays whole. Longer text is split into paragraphs, then into sentences with spaCy `en_core_web_sm`. List items are kept and split as text so source URLs stay searchable. Each chunk stores the file, page, heading, and split method. After this change, run ingest again so Chroma is rebuilt.

If Docker says a port is already allocated, another program is using 5432, 8000, 8080, 8081, or 8082. Stop that program, or change the host port in `docker-compose.yml`, then start the stack again.

Health checks:

```powershell
curl.exe http://127.0.0.1:8080/health
curl.exe http://127.0.0.1:8081/health
curl.exe http://127.0.0.1:8082/health
```

API `/health` returns 503 unless Chroma has `comms-docs`, the training ledger answers, and Gemini accepts the API key.

## Use

Ask the catalog:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/v1/chat -ContentType "application/json" -Body (@{ message = "What band is published for the E-LynX PNR-1000?" } | ConvertTo-Json) | ConvertTo-Json -Depth 6
```

Telegram commands:

- `/start` asks for Hebrew or English.
- `/whoami` shows the Telegram user id.
- `/identify admin` followed by `ADMIN_SECRET` marks that user as admin. The secret is not sent to Gemini.

After identify, an admin can ask the bot to add a device, delete a device, set an inventory count, or grant another Telegram user id permission to add devices. If any catalog field is missing, the bot asks for it and keeps the conversation until the device can be written. A complete device needs sku, name, manufacturer, family, form_factor, band, role, idf_use (`vendor_marketed`, `reported`, or `confirmed_press`), sources, and notes. `inventory_count` is optional when adding a device and defaults to 0.

If the API returns 404, 403, 500, 503, or another error, or if the API port cannot be reached, the Telegram bot replies with a short error instead of staying silent.

## Layout

```
  docker-compose.yml
  .env.example
  README.md
  data/          # PDF files the RAG indexer reads
  channel/       # Telegram polling
  api/           # Search, chat, and identify
  business-db/   # Catalog, ledger, and permissions
  ingest/        # PDF indexer
  deploy/        # GCP VM install and start scripts
```

## GCP

The same Compose stack can run on one Compute Engine VM. Use a machine with at least 8 GB RAM and a 50 GB disk, for example `e2-standard-2` in `me-west1-a`. Stop the bot on the PC before starting it on the VM. One Telegram token cannot poll from two places.

Create the VM from your PC, with your GCP project id:

```powershell
gcloud config set project YOUR_PROJECT_ID
gcloud compute instances create pashosh-assistant --zone=me-west1-a --machine-type=e2-standard-2 --boot-disk-size=50GB --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud
gcloud compute ssh pashosh-assistant --zone=me-west1-a
```

On the VM:

```bash
sudo bash deploy/install-docker.sh
sudo usermod -aG docker "$USER"
```

Log out and SSH in again, then clone this repository, copy `.env` onto the VM, and start the stack:

```bash
git clone https://github.com/royazu/Pashosh_song.git
cd Pashosh_song
git checkout cursor/gcp-vm-deploy-1c38
# copy .env into this folder. Do not commit it.
bash deploy/start.sh
curl http://127.0.0.1:8080/health
curl http://127.0.0.1:8081/health
```

The VM keeps Postgres and Chroma on Docker volumes. After a reboot, Docker starts the long-running services again. Run ingest again only after the PDF or the splitter changes.

## Stop

```powershell
docker compose down
```
