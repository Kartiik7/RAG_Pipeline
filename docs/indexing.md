# Indexing and publishing (Phase 8)

Phase 9 reads the active collection through the internal retrieval service. See [retrieval.md](retrieval.md) for tenant-filtered hybrid search, PostgreSQL visibility checks, model options, and local developer tools.

Phase 8 continues each `document.ingest` job from PostgreSQL `chunked` state through embeddings and Qdrant. It publishes the new version only after every point has been written and verified. PostgreSQL remains the authority for which version is active.

## Collection and payload

The default model is the configurable, provisional `BAAI/bge-small-en-v1.5` at 384 dimensions. A physical collection is named `chunks-<model-slug>-s1`; readers and writers resolve the configured `QDRANT_COLLECTION_ALIAS` (`chunks_active`). Dense vectors use the named vector `dense`, cosine distance. The text in the Qdrant `text` payload is exactly the contextualized chunk string produced in Phase 7. Page spans, section paths, token counts and other document metadata stay in PostgreSQL.

| Payload field | Qdrant index | Use |
|---|---|---|
| `tenant_id` | keyword, `is_tenant=true` | Mandatory isolation filter and tenant-scoped scoring corpus |
| `document_id` | keyword | Document delete and document scoping |
| `version_id` | keyword | Publish, count, retirement and reconciliation |
| `searchable` | boolean | Excludes unpublished/retired points from Phase 9 queries |
| `chunk_id` | none | PostgreSQL chunk join key |
| `chunk_index` | none | Stable order and point ID input |
| `indexed_at` | none | Reconciliation grace period |
| `text` | full-text word tokenizer, lowercase, English stemmer and stopwords, BM25 scoring | Full-text ranking |

Point IDs are UUIDv5 values derived from the version UUID and chunk index. Re-upserting the same version is idempotent. The Qdrant payload carries no filename, page spans, section path, personal data or embedding text in logs. The `text` value itself is stored for BM25 and is never logged.

All tenant-scoped Qdrant filters come from `rag_platform.indexing.index.tenant_filter`; the tenant is required. BM25 queries also pass `tenant_idf_params`, which scopes scoring statistics to the same tenant corpus. The only tenantless point scan is the reconciliation scroll; it runs in Qdrant and checks each candidate in PostgreSQL through that tenant's `tenant_transaction`.

## Publish sequence and recovery

The worker embeds stored chunk text locally, verifies the collection and Qdrant capability, checks the soft point ceiling, upserts deterministic points with `searchable=false`, verifies the exact version count, and sets the new version's points searchable. It then commits `document_versions.status='ready'`, embedding metadata and `documents.active_version_id` in one tenant transaction. That transaction changes the previous active version to `superseded`. The worker then deletes the prior version's Qdrant points and PostgreSQL chunks.

| Crash point | PostgreSQL state | Qdrant state | Retry result |
|---|---|---|---|
| Before upsert | Old active version remains; new version is `chunked` | No new points | Embeds and starts normally |
| During/after upsert | Old active version remains | Partial or complete new points are hidden (`searchable=false`) | Deterministic upsert completes the same IDs |
| After count verification | Old active version remains | New points are verified but hidden | Re-upsert and verify are safe |
| After `searchable=true`, before activation | Old active pointer remains | New points are flagged searchable | Phase 9 must still gate every result through the active PostgreSQL version; retry commits activation |
| After activation, before retirement | New version is `ready` and active; old is `superseded` | New version is searchable; old points may remain | Retry deletes superseded points and chunks |
| During retirement | New version remains active | Old points may be partly removed | Tenant/version delete is idempotent; retry finishes cleanup |
| After retirement | New version is active; old chunks are gone | Only the active version remains | Retry is a no-op except safe cleanup checks |

If a document/version disappears before activation, the worker removes its just-written points and succeeds quietly. Capacity, dimension/schema mismatch and embedding failures use fixed permanent codes. Connection failures, timeouts and Qdrant server errors retry as `index_unavailable`; the final job attempt records that fixed failure code and removes the new version's points when possible. Reconciliation cleans up any remaining failed-version points after the grace period.

## Capacity and local service limits

`INDEX_MAX_POINTS=150000` is a soft stop before writes. A 384-dimensional float32 vector is 1,536 bytes; budgeting 2 KiB for text gives an estimated 3,584 raw bytes per chunk before payload metadata, indexes, graph links, allocator overhead and replicas. The 150,000-point cap is about 538 MB of raw vector-plus-text bytes. On a 4 GB disk, raw arithmetic gives a ceiling of about 1.12 million chunks, but that is not a safe operational capacity for the 1 GB RAM tier: Qdrant indexes, graph/cache memory, metadata and the operating system are not included. Treat 150,000 as the current conservative estimate until measured against the real corpus. Qdrant Cloud was not configured, so capacity is not empirically validated.

The Qdrant Cloud free tier described by the project has 0.5 vCPU, 1 GB RAM and 4 GB disk, with suspension after one week idle and deletion after four weeks. The 150,000-point cap is therefore conservative and still needs a real-corpus measurement. No Cloud cluster was contacted for this phase.

## Model and alias changes

The current worker model is baked at its pinned revision and loaded offline. A model change creates a separate physical collection with that model's dimension and matching schema. Keep the current alias in place while rebuilding. Run a dry count first, rebuild into the new collection, verify per-version counts, then switch the alias only in an explicit second command:

```powershell
Set-Location backend
uv run --env-file ../.env python scripts/rebuild_index.py --dry-run
uv run --env-file ../.env python scripts/rebuild_index.py --collection chunks-bge-small-en-v1.5-s2
uv run --env-file ../.env python scripts/rebuild_index.py --collection chunks-bge-small-en-v1.5-s2 --switch-alias
```

The script iterates users from the identity table, lists each user's workspaces through `user_transaction`, and reads each workspace's ready versions/chunks through `tenant_transaction`. It includes the fixed demo workspace for reads. It does not grant the worker cross-tenant access. Re-running is safe because point IDs are stable. `--dry-run` only prints user, tenant, ready-version and chunk counts. Treat alias switching as a separate operator action after verifying the new collection.

## Reconciliation and delete runbooks

The worker scans payload identifiers and `indexed_at` without vectors at the configured interval. For each old tenant/version group, it checks the version under tenant RLS and removes points only when PostgreSQL reports it missing, deleted, failed or superseded. A deletion ceiling aborts the pass; if most scanned groups are absent from PostgreSQL, the worker reports counts only to protect against a database restore. Logs contain counts and exception class only.

`document.delete` first deletes points using tenant plus document filters across the recorded physical collections and active alias. If Qdrant is unavailable, the job retries while PostgreSQL rows and blobs remain available for another attempt. After the points are gone, the existing blob, registry and row deletion proceeds. Both steps are safe to repeat.

To inspect Qdrant 1.20 capabilities against a configured local or Cloud endpoint, use:

```powershell
Set-Location backend
uv run --env-file ../.env python scripts/verify_qdrant.py
```

The script creates and removes a throwaway collection. It checks collection/index setup, BM25 stemming, tenant-scoped BM25 statistics, dense and fused tenant isolation, counts, scroll and searchable exclusion. Do not run it against Cloud until the Cloud gate in the Phase 8 prompt has explicit approval and `.env.local` contains the Cloud endpoint/key.

## Cloud setup checklist

1. Create the Qdrant Cloud free cluster and choose its region.
2. Put `QDRANT_URL`, `QDRANT_API_KEY`, and optional `QDRANT_COLLECTION_ALIAS` in the ignored `.env.local`; keep the key out of chat and logs.
3. Confirm the URL is HTTPS and the key is secret-managed.
4. Ask for approval before any Cloud verification or publish/delete test. The approval must name the exact commands and must load `.env.local`, never `.env`.
5. Run `scripts/verify_qdrant.py` first. Stop on a failed capability check; do not substitute a different index or weaken tenant filtering.

## Deferred sparse-vector option

The current write path uses Qdrant's full-text BM25 scoring on the stored chunk text. Sparse BM25 vectors remain a documented fallback only. They are not generated or stored in Phase 8; adopting them requires a reviewed decision and the same tenant corpus filter for IDF statistics.

## Reproduce the local flow

Use the repository Compose project, apply migrations, and run the app profile with its worker. Upload a small text-based PDF through `POST /api/documents`, wait for its version to reach `ready`, then inspect the tenant-filtered point count. Upload a second version and confirm the first becomes `superseded` and loses its points/chunks. Delete the document and confirm the points are gone before its rows and blob are removed. No search endpoint is included in this phase.
