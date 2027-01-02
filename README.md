# RAG Document Intelligence Platform

This project is a multi-tenant document intelligence platform for asking questions about English text-based PDFs. Answers are grounded in retrieved document content and include page-level citations.

## Prerequisites

- Git
- Python 3.12
- `uv` 0.13.0
- Docker with Docker Compose v2 (needed for the local service stack and container checks)
- Node.js 26.15.1 (frontend tooling; see [`docs/frontend.md`](docs/frontend.md))

## Local setup

From the repository root in PowerShell:

```powershell
Copy-Item .env.example .env
```

Replace the `CHANGE_ME` values in `.env` with local random values. Do not commit `.env`.

Install the backend dependencies and run the checks:

```powershell
Set-Location backend
uv sync --locked
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src tests
uv run pytest
```

Start the API locally:

```powershell
uv run uvicorn --factory --app-dir src rag_platform.main:create_default_app --host 127.0.0.1 --port 8000 --no-access-log --loop asyncio:SelectorEventLoop
```

Open `http://127.0.0.1:8000/api/livez`. Interactive API documentation is at `http://127.0.0.1:8000/api/docs` in local and test environments.

For the frontend, run Vite at `http://localhost:5173`; its `/api` proxy forwards to this API. See the [frontend guide](docs/frontend.md).

Phase 6 adds authenticated PDF upload, listing, download, versioning, deletion and private blob cleanup. Phase 7 parses and chunks PDFs, Phase 8 embeds and publishes ready versions into Qdrant, and Phase 9 adds internal tenant-safe retrieval while PostgreSQL remains the active-version gate. See the [document lifecycle guide](docs/documents.md), [ingestion guide](docs/ingestion.md), [indexing guide](docs/indexing.md) and [retrieval guide](docs/retrieval.md).

## Local services and container

From the repository root:

```powershell
docker compose up -d
docker compose ps
docker compose --profile app up -d --build api
docker compose down
```

PostgreSQL and Qdrant are bound to loopback only. The `api` service is under the `app` profile and does not start with the default stack.
The same profile includes the separate durable-job worker; its wake listener is private to the Compose network.

To delete the local named volumes and rebuild the data stack from scratch:

```powershell
docker compose down --volumes
docker compose up -d --build
```

## Architecture

See [`docs/architecture/`](docs/architecture/) and its [decision records](docs/architecture/decisions/). Accepted ADRs are binding; embeddings, reranking, and fusion remain provisional pending their stated experiments.

For exact developer workflows, environment variables, and troubleshooting, see [`docs/development.md`](docs/development.md).
