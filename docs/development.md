# Development Guide

## Prerequisites

- Git
- Python 3.12
- `uv` 0.13.0
- Docker with Docker Compose v2 for PostgreSQL, Qdrant, and image checks
- Node.js 26.15.1 for frontend development (see [Frontend guide](frontend.md))

For local setup failures, see the [troubleshooting runbook](troubleshooting.md).

The dependency lock excludes package releases uploaded after 17 December 2026 so that newly released dependencies are not selected before they have aged for 14 days. Qdrant 1.20.4 is pinned because it is an explicit Phase 1 choice. Phase 9 moves the already-pinned `fastembed==0.10.0` and `qdrant-client==1.20.1` into the default dependency set for API retrieval. Worker-only Docling and PyTorch remain in the worker group. See [retrieval.md](retrieval.md).

Phase 6 adds `boto3==1.44.20` (PyPI release 7 December 2026; Apache-2.0; universal `py3-none-any` wheel, so Arm64-compatible) and dev-only `moto[s3]==5.2.6` (23 November 2026; Apache-2.0; universal wheel, so Arm64-compatible). Both met the 14-day rule when selected on 27 December. The production boto3/botocore/s3transfer/jmespath files add about 23 MB installed to the Python environment; Moto is dev-only and does not enter the production image.

Phase 3 promotes the already-pinned `httpx==0.29.0` from development to runtime dependencies. PyPI lists its release date as 26 November 2026, BSD-3-Clause license, and a `py3-none-any` wheel, so it is architecture independent and supports Arm64. It is 28 days old on 24 December 2026, meeting the 14-day dependency rule.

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
| `QDRANT_URL`, `QDRANT_COLLECTION_ALIAS`, `QDRANT_TIMEOUT_SECONDS` | Worker | Qdrant origin, active alias (`chunks_active`) and request timeout (15 seconds) |
| `EMBEDDING_MODEL`, `EMBEDDING_MODEL_PATH`, `EMBEDDING_BATCH_SIZE`, `EMBEDDING_THREADS` | Worker | Configurable provisional document embedder and baked local files; defaults are BGE-small, batch 32, two threads |
| `INDEX_UPSERT_BATCH`, `INDEX_MAX_POINTS` | Worker | Qdrant write batch (128) and soft collection ceiling (150,000 points) |
| `INDEX_ORPHAN_GRACE_HOURS`, `INDEX_RECONCILE_DAYS`, `INDEX_RECONCILE_MAX_DELETES` | Worker | Index cleanup age (24 hours), interval (7 days) and deletion ceiling (500) |
| `DATABASE_URL` | API | `rag_app` PostgreSQL connection; keep credentials local |
| `DATABASE_ADMIN_URL` | Provisioning and Alembic | Direct owner connection; never configure this on the API |
| `RAG_APP_PASSWORD`, `RAG_WORKER_PASSWORD` | Role provisioning | Local role passwords; generated or rotated locally |
| `NEON_POOLED_URL` | Neon tests | Pooled URL template for the Neon `dev` branch |
| `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW` | API | SQLAlchemy pool sizing |
| `DATABASE_POOL_TIMEOUT_SECONDS`, `DATABASE_CONNECT_TIMEOUT_SECONDS` | API | Pool checkout and connection timeouts |
| `WORKER_DATABASE_URL` | Worker | Restricted `rag_worker` connection; local direct URL and secure SSL mode outside local/test |
| `WORKER_WAKE_ADDRESS` | API | Optional private worker signal address, normally `worker:8765` in Compose |
| `WORKER_WAKE_HOST`, `WORKER_WAKE_PORT` | Worker | Private listener bind address; default `127.0.0.1:8765` |
| `WORKER_LEASE_SECONDS`, `WORKER_HEARTBEAT_SECONDS` | Worker | Lease and heartbeat cadence; defaults 120 and 30 seconds |
| `WORKER_SWEEP_SECONDS`, `WORKER_MAINTENANCE_SECONDS` | Worker | Recovery and expired-guest maintenance cadence; defaults one hour |
| `PUBLIC_BASE_URL` | API | Browser origin used by OAuth callbacks and origin checks |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | API | Optional Google OAuth application settings |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | API | Optional GitHub OAuth application settings |
| `REGISTERED_SESSION_ABSOLUTE_SECONDS`, `REGISTERED_SESSION_IDLE_SECONDS`, `GUEST_SESSION_ABSOLUTE_SECONDS`, `SESSION_TOUCH_INTERVAL_SECONDS` | API | Session expiry and activity policy |
| `GUEST_UPLOAD_LIMIT`, `GUEST_UPLOAD_BYTES_LIMIT`, `GUEST_UPLOAD_PAGES_LIMIT`, `GUEST_QUESTIONS_PER_DAY` | API | Guest limits for later upload and question phases |
| `GUEST_SESSIONS_PER_HOUR_PER_IP`, `GUEST_SESSIONS_PER_DAY_PER_IP`, `GUEST_SESSIONS_GLOBAL_PER_DAY` | API | Guest creation limits |
| `AUTH_RATE_LIMIT_PER_MINUTE`, `API_RATE_LIMIT_PER_MINUTE`, `SESSION_RATE_LIMIT_PER_MINUTE` | API | Authentication, coarse API, and reusable session limits |
| `TRUSTED_PROXY_CIDRS` | API | CIDRs trusted to supply `X-Forwarded-For`; empty trusts none |
| `BLOB_STORE`, `BLOB_LOCAL_ROOT` | API, worker | `local` or `oci`; local private object root (shared volume in Compose) |
| `OCI_S3_ENDPOINT`, `OCI_S3_REGION`, `OCI_S3_BUCKET` | API, worker | OCI S3-compatible endpoint, region and private bucket |
| `OCI_S3_ACCESS_KEY`, `OCI_S3_SECRET_KEY` | API, worker | OCI S3 compatibility credentials; secrets, keep local |
| `REGISTERED_UPLOAD_BYTES_LIMIT`, `WORKSPACE_DOCUMENT_LIMIT`, `WORKSPACE_STORED_BYTES_LIMIT` | API | Per-upload and per-workspace registered limits |
| `USER_UPLOADS_PER_DAY`, `GLOBAL_UPLOAD_BYTES_PER_DAY`, `UPLOAD_RATE_LIMIT_PER_MINUTE` | API | Daily upload quotas and session rate limit |
| `BLOB_ORPHAN_GRACE_SECONDS`, `BLOB_RECONCILE_DELETE_CEILING` | API, worker | Orphan retention and maximum deletions per reconciliation |

The API reads its settings from process environment variables. Docker Compose reads the root `.env` file automatically. Do not commit `.env` or use real credentials in `.env.example`.

## Database setup (Phase 2)

Keep `DATABASE_ADMIN_URL` out of the API process. The owner connection is for role provisioning and Alembic only; runtime connections use `DATABASE_URL` as `rag_app`. See [Database foundation](database.md) for role setup, migrations, RLS and Neon steps. The readiness route wakes PostgreSQL, so uptime monitors must use `/api/livez` only.

## Authentication (Phase 3)

See [Authentication and sessions](authentication.md) for OAuth setup, callback URLs, cookie and CSRF behaviour, guest limits and the manual browser checklist. Never put provider credentials in chat or commit them.

Frontend development uses `http://localhost:5173`. Set `PUBLIC_BASE_URL=http://localhost:5173`, configure provider callbacks at `http://localhost:5173/api/auth/<provider>/callback`, and restart the API. Vite proxies `/api` while preserving the browser origin.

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
uv run uvicorn --factory --app-dir src rag_platform.main:create_default_app --host 127.0.0.1 --port 8000 --no-access-log --loop asyncio:SelectorEventLoop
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

The default stack starts PostgreSQL 18.7 and Qdrant 1.20.4; both ports bind to `127.0.0.1`. The API container is opt-in under the `app` profile. PostgreSQL is pinned to the official `18.7-bookworm` image digest. PostgreSQL 18 stores its cluster under `/var/lib/postgresql/18/docker`; Compose sets `PGDATA` there and mounts the named volume at `/var/lib/postgresql`.

When switching the local database from PostgreSQL 17 to 18, run `docker compose down` (without `-v`) before recreating the stack. The new `postgres18_data` volume starts empty, while the old PostgreSQL 17 volume remains untouched. Provision the database roles, run migrations, and rerun the database tests. Delete the old volume manually only when its data is no longer needed; check its exact name with `docker volume ls` first. Avoid `docker compose down -v` because it also removes the Qdrant data volume.

The `app` profile also starts the separate durable-job worker. Its wake listener is exposed only on the Compose network, never published to the host. API and worker share the `blob_data` volume. Local filesystem storage is the default; production requires OCI. For local processes, set `PYTHONPATH=src`, then start the worker from `backend` with `uv run --env-file ../.env python -m rag_platform.worker`; use the same absolute `BLOB_LOCAL_ROOT` for API and worker, and set `WORKER_WAKE_ADDRESS=127.0.0.1:8765` for prompt local deletion. See [`worker.md`](worker.md) and [`documents.md`](documents.md).

Phase 8 keeps Qdrant credentials in service settings; Compose uses its internal `qdrant:6333` hostname. Apply the current migrations and run the capability and indexing tests from `backend`:

```powershell
uv run --env-file ../.env alembic upgrade head
uv run --env-file ../.env python scripts/verify_qdrant.py
uv run --env-file ../.env pytest -m qdrant -rs -p no:cacheprovider
uv run --env-file ../.env pytest -m embed -rs -p no:cacheprovider
uv run --env-file ../.env python scripts/rebuild_index.py --dry-run
```

The embed test uses the baked/downloaded pinned model and runs offline. `scripts/rebuild_index.py --dry-run` enumerates users and each user's workspaces with the documented user/tenant transaction contexts; it does not write to Qdrant.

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
- **readyz says postgres down, guest and session return 503, no log lines:** on Windows, Uvicorn 0.56.0 defaults to `ProactorEventLoop` unless reload is enabled, and psycopg's async connection requires a selector loop. Start the API with `--loop asyncio:SelectorEventLoop`; the API also logs this loop mismatch at startup when a database engine is configured.
- **Dependency lock reports a mismatch:** do not edit `uv.lock` manually. From `backend`, run `uv lock` only after reviewing the dependency-age policy, then run `uv sync --locked`.
