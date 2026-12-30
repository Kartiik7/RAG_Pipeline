# Local development troubleshooting

This runbook covers the local issues seen while setting up Phase 7. Run commands from the directory shown. Keep `.env`, URLs, passwords, fixture PDFs, and command output containing secrets out of chat and Git.

## `ModuleNotFoundError: No module named 'psycopg'`

This usually means the system Python was used instead of the repository's locked environment. From `backend`:

```powershell
uv sync --locked
uv run --locked python -c "import psycopg; print(psycopg.__version__)"
```

Run project commands through `uv run --locked`; avoid installing packages into global Python. For role provisioning, from the repository root, use `uv run --project backend --env-file .env python scripts/provision_roles.py`.

## Docker commands cannot connect to Docker Desktop

Errors mentioning `dockerDesktopLinuxEngine`, a missing named pipe, or permission denied mean the command could not reach the Docker engine. Start or restart Docker Desktop, wait until its Linux engine is ready, then retry from the repository root:

```powershell
docker compose ps
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
```

If Docker Desktop is running but the pipe is still stale after Windows sleep, quit Docker Desktop, run `wsl --shutdown`, restart Docker Desktop, then retry. Use this repository's Compose project only.

## Database timeout, refused connection, or worker `OperationalError`

Check in this order from the repository root:

```powershell
docker compose ps
Test-NetConnection 127.0.0.1 -Port 5432
docker compose exec postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

If only Qdrant is listed, PostgreSQL is not running. If Postgres is listed as unhealthy or exited, inspect its last log lines:

```powershell
docker compose logs postgres --tail 30
```

`ConnectionTimeout` from Alembic, the API, and the worker points first to the database listener/container. Fix that before debugging those callers. `Connection refused` means the host rejected the connection immediately; a timeout means it waited without completing the connection. Either way, confirm the container and port before continuing.

Check `.env` targets without printing credentials, from `backend`:

```powershell
uv run --locked --env-file ../.env python -c "import os; from sqlalchemy.engine import make_url; a=make_url(os.environ['DATABASE_URL']); b=make_url(os.environ['DATABASE_ADMIN_URL']); print(a.host,a.port,a.database,'|',b.host,b.port,b.database)"
```

For local Compose both hosts should be `127.0.0.1` and ports `5432`. Do not paste the full URLs.

## Postgres 18 says the data directory has an old layout

Postgres 18 uses `PGDATA=/var/lib/postgresql/18/docker` and mounts the named volume at `/var/lib/postgresql`. If logs say files exist in an incompatible old layout, the volume contains a cluster from another major version. This is a data-format issue, not a port-forwarding fix.

If the data matters, stop here and preserve the volume. Use a PostgreSQL major-version upgrade (`pg_upgrade`) or dump it with the matching old server and restore into a new PostgreSQL 18 volume. Do not change `PGDATA` to make the error disappear, and do not run `docker compose down -v`.

If the local database is disposable, reset only its volume. Confirm the exact name using `docker volume ls`; the current Compose volume is `rag_pipeline_postgres18_data`. From the repository root:

```powershell
docker compose stop postgres
docker compose rm -f postgres
docker volume rm rag_pipeline_postgres18_data
docker compose up -d postgres
docker compose exec postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Removing the container first releases its reference to the volume. This deletes the local Postgres database. It does not delete the Qdrant volume. Never use `docker compose down -v` for this reset.

## Fresh database says role `rag_app` does not exist

The migrations grant privileges to `rag_app` and `rag_worker`; a new Postgres volume does not contain those roles. After the server accepts connections, provision them from the repository root:

```powershell
uv run --project backend --env-file .env python scripts/provision_roles.py
```

The script uses the values already in `.env`, sets/rotates the role passwords to those values, and reports role attributes without printing passwords. Keep `DATABASE_URL` and `WORKER_DATABASE_URL` passwords aligned with `RAG_APP_PASSWORD` and `RAG_WORKER_PASSWORD` respectively. Then, from `backend`:

```powershell
uv run --locked --env-file ../.env alembic upgrade head
$env:REQUIRE_DB_TESTS = '1'
uv run --locked --env-file ../.env pytest -m db -rs -p no:cacheprovider
```

## Worker logs `OperationalError`

The worker needs the same healthy local Postgres and an applied schema as the API. Confirm `WORKER_DATABASE_URL` uses `rag_worker`, points at `127.0.0.1:5432`, and matches `RAG_WORKER_PASSWORD`. Do not point it at the owner/admin URL. Start the worker only after the database checks above pass. Its log should name the exception class; check Postgres connectivity and worker role provisioning before treating it as an ingestion-code failure.

## Pytest cannot access its default Windows temp directory

If pytest reports `PermissionError: [WinError 5]` for `AppData\Local\Temp\pytest-of-<user>`, point pytest at a fresh temp directory inside `backend`:

```powershell
uv run --locked --env-file ../.env pytest -m ingest -rs -p no:cacheprovider --basetemp .pytest-tmp-phase7
```

Use a new, unused directory name each run. Pytest recreates its `--basetemp` directory. The `tmp_path` test fixtures and synthetic PDFs stay under that directory.

## CPU wheel build hangs or Docker build fails at PyTorch

First make sure Docker itself is reachable; a missing engine pipe means the build did not start and says nothing about Docker DNS. Keep the configured CPU index. To compare host reachability, use the exact wheel URL recorded in `uv.lock` and request it twice; record HTTP status, DNS/connect/total timing, and byte count. Check whether proxy variables are set without printing their values. Do not switch indexes to work around a network failure.

If the worker build installs dependencies and then fails with `ModuleNotFoundError: No module named 'docling'` while baking model artifacts, check that the script uses the worker builder environment at `/opt/venv/bin/python`. The system Python in the builder does not contain the locked worker dependencies.

If an Arm64 worker build resolves `torch` from PyPI but importing it reports missing `libcudart.so` or `libcublasLt.so`, the resolved wheel is not functioning as a CPU-only build in that environment. Keep the lock and index unchanged while diagnosing it. Do not add NVIDIA runtime packages or switch indexes without an approved dependency decision; see the current [benchmark report](experiments/e2-docling-benchmark.md).

## Phase 7 verification sequence

After the database is healthy and provisioned, from `backend`:

```powershell
uv run --locked --env-file ../.env alembic current
uv run --locked --env-file ../.env alembic upgrade head
$env:REQUIRE_DB_TESTS = '1'
uv run --locked --env-file ../.env pytest -m db -rs -p no:cacheprovider
uv run --locked --env-file ../.env pytest -m ingest -rs -p no:cacheprovider
```

The current migration head is `0005_ingestion`. The database suite includes migration reversibility and RLS/grant guards. The ingestion suite includes real-Docling checks when the pinned local model artifacts are available. The first real-Docling run may take several minutes while artifacts are fetched. Keep benchmark PDFs under ignored `fixtures-private/`; do not commit or upload them.

For the Phase 7 benchmark close, use the existing worker Compose service, keep the 300-second timeout and 100-page cap, and report native and container results separately. Do not report container memory or image size unless the worker image actually built and ran under the requested 2 CPU / 6 GB limit. See [the Phase 7 benchmark report](experiments/e2-docling-benchmark.md).

## Git and private files

Check the branch and working tree before changes:

```powershell
git branch --show-current
git status --short
```

Keep `.env*` and `fixtures-private/` out of commits. Work on the requested phase branch, commit locally when complete, and do not push unless asked.
