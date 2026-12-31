# Documents and original-file lifecycle (Phase 6)

This phase stores English text-based PDF originals and document metadata. Uploaded versions begin as `pending`; Phase 7 parses and chunks them asynchronously, and Phase 8 embeds and indexes them before setting a version `ready` and updating `documents.active_version_id`. There is no multipart transport and no public or presigned file URL.

## API contract

All unsafe routes require the authenticated session, matching CSRF token and same-origin request checks. Upload a raw body with `Content-Type: application/pdf` and a percent-encoded UTF-8 `X-Filename` header.

| Method and path | Success | Notes |
|---|---|---|
| `POST /api/documents` | `201` new; `200` duplicate | JSON contains `document`, `version`, and `duplicate` |
| `POST /api/documents/{id}/versions` | `201` | Creates the next pending version without changing active version |
| `GET /api/documents?scope=own\|demo&limit=50&cursor=...` | `200` | Newest first, page size at most 50, opaque cursor |
| `GET /api/documents/{id}?scope=own\|demo` | `200` | Detail and version metadata |
| `GET /api/documents/{id}/file?scope=own\|demo&version_id=...` | `200` | Streams original bytes with `application/pdf`, `nosniff`, `private, no-store`, and sandbox CSP |
| `DELETE /api/documents/{id}` | `202` | Hides immediately; queues blob cleanup after commit and wakes the worker |

Upload errors use the existing JSON envelope: `payload_too_large` (413), `invalid_file` (422), and `quota_exceeded` (429). Cross-tenant, missing and deleted IDs return `not_found` (404). No response exposes tenant IDs, storage keys, hashes or internal exceptions.

## Limits

Defaults are 20 MB per registered upload, 10 MB per guest upload, 50 live documents and 300 MB stored per registered workspace, 3 uploads and 30 MB total per guest workspace, 25 registered uploads per user per day, 1 GiB global bytes per day, and 10 uploads per session per minute. Quota settings are starting values and can be adjusted. Workspace and global quota rows are checked before object storage writes. The temporary file is streamed with a hard cap and SHA-256; the extension and declared media type do not establish that content is a PDF. This phase checks the `%PDF-` signature only. Deep PDF checks are Phase 7 work.

## Storage and registry

Storage keys are generated as `blobs/<32 lowercase hex>` and never contain user filenames. The local adapter resolves every path under `BLOB_LOCAL_ROOT`, writes to a temporary file and atomically renames. The OCI adapter uses the private bucket through the S3-compatible endpoint, SigV4 and path-style addressing. Credentials are secret settings. API and worker must see the same local root; Compose mounts a shared named volume at `/home/app`, with the blob root at `/home/app/blobs` (the image's existing app-owned home directory).

Before writing an object, the API creates a `stored_blobs` registry row with a null `version_id`. After writing the object, one tenant transaction creates the document/version; then the registry is linked to the version. A failure can leave a null-version row, deliberately reclaimed after the 24-hour grace period. Registry rows have no tenant ID: the worker needs a global object-to-version registry for orphan reconciliation, but receives no cross-tenant policy on document tables. Documents and versions are forced-RLS tenant-owned tables. Writes include a workspace-kind check that rejects the `demo` tenant.

## Deletion and reconciliation

Delete soft-deletes a document and inserts `document.delete` into the same tenant transaction, then calls `wake_worker()` after commit. The worker deletes Qdrant points with tenant plus document filters first, then deletes original objects and registry rows before deleting version/document rows. If Qdrant is unavailable, the job retries and leaves PostgreSQL rows and blobs available for the next attempt. Retries are safe and already-deleted points or missing objects are success. Reconciliation removes old null-version registry entries. Once a week it lists the private bucket and removes objects older than the grace period that have no registry entry. The sweep switches to report-only mode if the registry is empty but objects exist. A deletion ceiling of 100 objects per run aborts oversized cleanup. Keep a distinct bucket for each environment; never point development at production data.

## OCI setup checklist

1. Create a private Object Storage bucket in the OCI home region and a dedicated S3-compatible customer secret/access key for the application.
2. Find the namespace, region and S3-compatible endpoint. The endpoint supplied to the SDK includes the namespace and region, for example `https://<namespace>.compat.objectstorage.<region>.oraclecloud.com`.
3. Put `BLOB_STORE=oci`, the endpoint, OCI region identifier, bucket, access key and secret key in the ignored `.env.local`; do not paste credentials into chat. Production requires HTTPS.
4. Load those values into the API and worker environments. Keep the same bucket and settings across both processes, with separate buckets per environment.
5. Verify with a development bucket: upload a known PDF, download and compare bytes, delete it and observe the worker remove it, then test an old registered orphan and an unregistered old object. A real OCI check is gated and must be explicitly approved before running.

Oracle documents path-style endpoint configuration and S3 compatibility [here](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/s3compatibleapi.htm), lists supported operations and checksum behaviour [here](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/s3compatibleapi_topic-Amazon_S3_Compatibility_API_Support.htm), and documents hosted-style support [here](https://docs.oracle.com/en-us/iaas/Content/Object/s3-virtual-style.htm). OCI supports the S3 compatibility API in the home region. Boto3 is configured for SigV4, path-style addressing, bounded standard retries and connect/read timeouts. Request and response checksum handling is set to `when_required` because OCI checksum trailer support is selective; it validates supported trailers but does not persist CRC trailer metadata.

## Phase 7 and Phase 8 hooks

Phase 7 enqueues `document.ingest` in the same tenant transaction that creates each document version, then wakes the worker after commit. A catch-up scan for pending versions is deliberately not built: it would require a cross-tenant read that row-level security forbids. Stuck or legacy versions are handled by the operator command `scripts/reingest_version.py` and the Phase 7 ingestion runbook. Phase 8 continues the same job from `chunked` to `ready`, atomically publishes `active_version_id`, and extends `document.delete` to remove index entries before deleting rows. See [indexing.md](indexing.md).

## Windows local smoke check

From the repository root, start PostgreSQL and apply the current migrations using the local instructions in [`database.md`](database.md). Set `BLOB_STORE=local` and use the same absolute `BLOB_LOCAL_ROOT` for API and worker. Set `WORKER_WAKE_ADDRESS=127.0.0.1:8765` in the ignored `.env` or process environment for prompt local deletion; otherwise the worker processes queued deletes on its next sweep. Start the worker from `backend` with `PYTHONPATH` set:

```powershell
$env:PYTHONPATH = 'src'
uv run --env-file ../.env python -m rag_platform.worker
```

In another PowerShell terminal, start the API with `uv run uvicorn --factory --app-dir src rag_platform.main:create_default_app --host 127.0.0.1 --port 8000 --no-access-log --loop asyncio:SelectorEventLoop`. Sign in or create a guest session from the frontend, keep its session cookie and CSRF token in browser memory, then send raw PDF bytes to `POST /api/documents` with `Content-Type: application/pdf` and a percent-encoded `X-Filename`. Download `/api/documents/{id}/file`, compare the bytes, then delete and watch the worker log counts/IDs without filenames or keys. Ctrl+C stops the worker. The Phase 12 UI is not part of this phase.
