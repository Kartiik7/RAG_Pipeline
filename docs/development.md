# Development Guide

## Prerequisites

- Git
- Python 3.12
- `uv` 0.13.0
- Docker with Docker Compose v2 for PostgreSQL, Qdrant, and image checks

The dependency lock excludes package releases uploaded after 8 December 2026 so that newly released dependencies are not selected before they have aged for 14 days. Qdrant 1.20.4 is pinned because it is an explicit Phase 1 choice.

## Environment

Copy the example file from the repository root and replace placeholder values locally:

```powershell
Copy-Item .env.example .env
```

| Variable | Used by | Purpose |
|---|---|---|
| `ENVIRONMENT` | API, Compose | `local`, `test`, or `production`; defaults to `local` |
| `LOG_LEVEL` | API, Compose | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`; defaults to `INFO` |
| `APP_VERSION` | API, Compose | Liveness response version; defaults to `0.1.0` |
| `POSTGRES_DB` | Compose/PostgreSQL | Local database name |
| `POSTGRES_USER` | Compose/PostgreSQL | Local database user |
| `POSTGRES_PASSWORD` | Compose/PostgreSQL | Local database password; use a random local value |
| `QDRANT_API_KEY` | Compose/Qdrant | Local Qdrant API key; use a random local value |
| `DATABASE_URL` | API | `rag_app` PostgreSQL connection; keep credentials local |
| `DATABASE_ADMIN_URL` | Provisioning and Alembic | Direct owner connection; never configure this on the API |
| `RAG_APP_PASSWORD`, `RAG_WORKER_PASSWORD` | Role provisioning | Local role passwords; generated or rotated locally |
| `NEON_POOLED_URL` | Neon tests | Pooled URL template for the Neon `dev` branch |
| `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW` | API | SQLAlchemy pool sizing |
| `DATABASE_POOL_TIMEOUT_SECONDS`, `DATABASE_CONNECT_TIMEOUT_SECONDS` | API | Pool checkout and connection timeouts |

The API reads its settings from process environment variables. Docker Compose reads the root `.env` file automatically. Do not commit `.env` or use real credentials in `.env.example`.

## Database setup (Phase 2)

Keep `DATABASE_ADMIN_URL` out of the API process. The owner connection is for role provisioning and Alembic only; runtime connections use `DATABASE_URL` as `rag_app`. See [Database foundation](database.md) for role setup, migrations, RLS and Neon steps. The readiness route wakes PostgreSQL, so uptime monitors must use `/api/livez` only.

## Backend setup and checks

From the repository root:

```powershell
Set-Location backend
uv sync --locked
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src tests
uv run pytest
```

Run the API from `backend`:

```powershell
uv run uvicorn --factory --app-dir src rag_platform.main:create_default_app --host 127.0.0.1 --port 8000 --no-access-log
```

The database-free liveness route is `GET /api/livez`. Interactive docs are available at `/api/docs` in local and test environments and disabled in production.

## Local service stack

From the repository root, after creating `.env`:

```powershell
docker compose up -d
docker compose ps
docker compose logs --follow postgres qdrant
docker compose --profile app up -d --build api
docker compose down
```

The default stack starts PostgreSQL 17.11 and Qdrant 1.20.4; both ports bind to `127.0.0.1`. The API container is opt-in under the `app` profile.

To discard the local database and Qdrant data and rebuild the stack from scratch:

```powershell
docker compose down --volumes
docker compose up -d --build
```

The `--volumes` option deletes the local named volumes and their data.

## Container image

From the repository root:

```powershell
docker build --platform linux/amd64 -t rag-platform:local ./backend
docker build --platform linux/arm64 -t rag-platform:local-arm64 ./backend
```

The Dockerfile uses a pinned Python 3.12 base image, installs only production dependencies in a builder stage, runs as a non-root user, and uses the Python standard library for its liveness health check.

## Troubleshooting

- **Docker CLI is not available:** Docker was not installed or on `PATH` in the environment where this guide was prepared. Install Docker Desktop with Compose v2, restart the terminal, then verify `docker --version` and `docker compose version`.
- **Compose reports a missing variable:** confirm `.env` exists at the repository root and replace each `CHANGE_ME` placeholder with a random local value.
- **Local liveness endpoint is unavailable:** confirm the API process is running and use `http://127.0.0.1:8000/api/livez`.
- **Dependency lock reports a mismatch:** do not edit `uv.lock` manually. From `backend`, run `uv lock` only after reviewing the dependency-age policy, then run `uv sync --locked`.
