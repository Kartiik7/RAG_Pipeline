# ADR 0021: Indexing and publishing

- Status: Accepted
- Date: 2026-12-31
- Deciders: platform owner

## Context

Phase 7 stores contextualized chunks in PostgreSQL and ends each successful ingestion at `chunked`. Phase 8 must write document embeddings and text to a shared Qdrant collection while preserving tenant isolation and keeping the prior version available until a replacement is fully indexed. Qdrant has no PostgreSQL row-level security, so filter construction and PostgreSQL publication state must form the write/read boundary.

## Decision

- Use `fastembed` with `BAAI/bge-small-en-v1.5` as a configurable provisional default. Embed only the exact Phase 7 contextualized chunk string; do not add query-side instruction or retrieval code in this phase. Model files are pinned, baked into the worker image, hash-verified and loaded offline.
- Use `qdrant-client` 1.20.x with Qdrant 1.20.x. Store a named cosine dense vector called `dense` and the chunk text for Qdrant full-text BM25. Index `tenant_id` as a tenant keyword, `document_id` and `version_id` as keywords, and `searchable` as a boolean. Configure English stemming and stopwords on the BM25 text index.
- Put each model/schema generation in a physical collection whose name includes a model slug and schema version. Use the `chunks_active` alias for readers and normal writers. A rebuild targets a separate collection and changes the alias only through an explicit operator flag.
- Generate point UUIDv5 identifiers from the version UUID and chunk index. Include only tenant/document/version/chunk identifiers, ordering, searchable flag, indexed timestamp and BM25 text in the point payload.
- Build every tenant-scoped Qdrant filter through `tenant_filter`, which requires a tenant UUID. BM25 text and sparse-IDF queries must scope their statistics to that same tenant with `tenant_idf_params`. Qdrant operations must not bypass the shared tenant filter. Index reconciliation is the only tenantless Qdrant scroll and never performs a cross-tenant PostgreSQL read.
- Keep PostgreSQL chunks as the rebuild source. The worker reuses `document.ingest`, resumes from `chunked`, upserts points as not searchable, verifies per-version counts, then sets the points searchable. It commits `ready`, model metadata and `documents.active_version_id` in one tenant transaction, and retires the old version's points and chunks afterward. Every future read must still join or otherwise gate by the active PostgreSQL version.
- Delete Qdrant points before document rows and blobs. Retry Qdrant failures while the PostgreSQL records remain available. Scheduled reconciliation removes aged points only after tenant-scoped PostgreSQL checks confirm the version is missing, deleted, failed or superseded. Reconciliation has a deletion ceiling and a report-only mode for likely database restores.
- Keep capacity as a configurable soft limit. Rebuild from tenant-scoped PostgreSQL transactions; the worker receives no additional cross-tenant database grants. Do not implement search/retrieval endpoints, reranking, fusion, LLM calls, UI, query embeddings or sparse-vector fallback in Phase 8.

## Consequences

The previous active version stays selected until the new version is count-verified and the PostgreSQL activation transaction commits. A crash before that transaction leaves the old version active; a crash after it leaves the new version active and cleanup resumable. Deterministic IDs make upsert retries idempotent. Uncommitted Qdrant points are not visible to future retrieval because PostgreSQL active-version state remains the final gate.

Every Qdrant operation and test must preserve tenant scope. BM25 statistics require a tenant corpus parameter as well as a result filter. A model change requires a separate collection rebuild and explicit alias switch. The embedding model remains provisional until experiment E4.

## Reconsideration

Revisit this decision after Phase 10 E4 selects an embedding model, after measured local and Cloud capacity tests, or if Qdrant 1.20 full-text BM25 or tenant-scoped scoring is unavailable on the selected cluster. Do not silently replace the source, scoring semantics or isolation filter.
