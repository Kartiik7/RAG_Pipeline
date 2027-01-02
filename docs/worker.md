# Job worker (Phase 5)

Phase 5 supplies the durable queue foundation. Phase 6 registers `document.delete`, with an identifier-only document ID payload. Phase 8 extends that handler to remove tenant-filtered Qdrant points before it deletes original objects, registry rows, versions and the document. Missing points or objects count as success; Qdrant failure leaves rows and blobs for a retry. The `document.ingest` handler now resumes `chunked` versions and publishes indexed versions as `ready`.

## State machine and timing

```text
queued ──claim──> running ──success──> succeeded
                     │
                     ├──permanent error──> failed
                     ├──transient error──> retry_wait ──due claim──> running
                     ├──last attempt error──> failed
                     ├──expired lease──> queued (or failed when exhausted)
                     └──shutdown──> queued (attempt refunded)
```

Claiming uses `FOR UPDATE SKIP LOCKED`; attempts increment at claim time. Each running job has a lease. Defaults are a 120 second lease and a 30 second heartbeat. Updates after execution are fenced by job ID, attempt number, and lease owner, so a stale worker cannot overwrite a newer attempt. Each worker process runs one job at a time; multiple processes can claim distinct jobs.

| Attempt | Base retry delay | Jitter range |
|---|---:|---:|
| 1 | 30 seconds | 24–36 seconds |
| 2 | 2 minutes | 96–144 seconds |
| 3+ | 8 minutes | 384–576 seconds |

`PermanentJobError` ends the job immediately. `TransientJobError`, timeouts, and unexpected exceptions use a retry; the final attempt becomes failed. Error storage contains only fixed kind/code values (`unknown_job_type`, `invalid_payload`, `permanent_error`, `transient_error`, `timeout`, `unexpected_error`), never exception text.

## Enqueue and wake

Call `enqueue_job` on the `TenantConnection` yielded by `tenant_transaction`. This keeps the job atomic with the tenant change that requires it. Payloads must be small JSON objects containing identifiers only. A live `(type, dedupe_key)` duplicate returns the existing job. The key is tenant-hashed before storage, so equal caller keys in different tenants cannot collide.

After the transaction context commits, call `await wake_worker(settings.worker_wake_address)`. The function sends one best-effort byte and never raises if the listener is unavailable. Do not send the signal before commit: the worker could wake before the row is visible. The listener bounds input, coalesces signals, and is private to the Compose network.

The worker performs one startup recovery sweep and drains due work. After a drain it asks PostgreSQL once for the next scheduled time, then waits for that deadline, a wake byte, or the hourly sweep. It issues no database queries while idle. Polling would keep a sleeping Neon compute active and spend its compute-hour quota. Lost signals are recovered by the startup and hourly sweeps.

Expired guests and unlinked object registry records are cleaned during scheduled maintenance. Blob reconciliation deletes registry-only orphans after the configured grace period and performs an aged bucket listing sweep weekly. The sweep is report-only if the registry is empty while the bucket contains objects. A per-run deletion ceiling aborts excessive cleanup; logs report counts only.

Index reconciliation runs on `INDEX_RECONCILE_DAYS` (default seven). Its Qdrant scroll is the only cross-tenant point scan; PostgreSQL checks for each tenant/version use `tenant_transaction`. It removes only old points whose version is missing, deleted, failed or superseded. The deletion ceiling aborts large batches, and a majority of missing PostgreSQL rows triggers report-only mode. Logs contain counts and exception classes, never chunk text, filenames, storage keys, vectors or API keys. The worker loads the configured, baked embedding model once per process with offline flags enabled.

## Tenant access and scheduled purge

The job's tenant ID comes from the row inserted under `tenant_transaction` and is immutable to `rag_worker`. A handler must open tenant data access with `JobContext.tenant_transaction()`; it must not use system-wide reads for tenant records. The sole cross-tenant worker policy is on `jobs`. Workspace and membership access used by `purge_expired` remains bound to the existing tenant/user context policies. Scheduled purge logs counts only and catches failures without stopping the worker.

## Local run

Set a local `WORKER_DATABASE_URL` for the restricted `rag_worker` role in the root `.env`; never point the worker at `DATABASE_ADMIN_URL`. Apply migrations through `head` and provision the worker role using the existing local database instructions. Then, from `backend`:

```powershell
uv run --env-file ../.env python -m rag_platform.worker
```

The worker checks that its database role is not superuser or `BYPASSRLS`, performs recovery and purge, logs `worker_started` and purge counts, and exits cleanly on Ctrl+C. On Windows its entry point explicitly uses `SelectorEventLoop`; it also logs a clear error if an incompatible `ProactorEventLoop` is detected. The TCP listener binds to `WORKER_WAKE_HOST` and `WORKER_WAKE_PORT` (loopback by default). Do not expose it publicly.

For Compose, `docker compose --profile app up -d --build` starts the API and worker together. The API sends wake signals to `worker:8765`; Compose does not publish that port to the host.

## Operations

- **Stuck running job:** inspect status, attempts, `lease_expires_at`, and heartbeat age using an owner connection. Do not edit lease fields while a worker may still be active. The recovery sweep requeues expired leases and marks exhausted jobs failed.
- **Failed job:** inspect only the fixed `last_error_kind` and `last_error_code`. There is intentionally no operator CLI or automatic retry of terminal failures in this phase.
- **Manual requeue:** after confirming the old handler is no longer running and reviewing the row, an owner may reset one known job with a transaction such as:

  ```sql
  UPDATE jobs
  SET status = 'queued', attempts = 0, run_after = now(),
      lease_owner = NULL, lease_expires_at = NULL, heartbeat_at = NULL,
      last_error_kind = NULL, last_error_code = NULL, finished_at = NULL,
      updated_at = now()
  WHERE id = '<reviewed-job-uuid>' AND status = 'failed';
  ```

  This is an owner-only manual operation. The application and worker roles cannot reset tenant identity, type, payload, or dedupe key.
- **Expired lease:** inspect the attempt and lease timestamps; the hourly/startup sweep handles recovery. Do not run requeue SQL for a live or unexpired lease.

## Manual verification checklist

1. Confirm local PostgreSQL is healthy, migrations are at `head`, and the worker URL uses `rag_worker`.
2. Start the worker with the command above and confirm `worker_started`, `scheduled_purge_completed`, `blob_reconciliation_completed` and `index_reconciliation_completed` contain counts but no payload or credentials.
3. Press Ctrl+C on Windows and confirm a clean exit. If testing a handler, use test-only handlers; the shipped registry intentionally has none.
4. For Compose, confirm `docker compose --profile app ps` shows both API and worker and that `docker compose port worker 8765` returns no host mapping.
5. Keep Neon checks gated and do not use readiness probes as uptime checks; the worker's idle path makes no database calls.
