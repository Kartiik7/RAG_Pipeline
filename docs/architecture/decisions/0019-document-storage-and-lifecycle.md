# ADR 0019: Document storage and lifecycle

**Status:** Accepted (27 December 2026)

## Context

Original PDFs must survive disposable API and worker containers, remain private, and be isolated by workspace. The database and object store cannot share a transaction.

## Decision

- Accept only raw PDF bodies with `Content-Type: application/pdf` and a percent-encoded UTF-8 `X-Filename`. Stream through a temporary file under a hard cap while computing SHA-256.
- Use random `blobs/<32 lowercase hex>` keys and a private `BlobStore` abstraction. Development uses atomic local files; production uses OCI Object Storage through its S3-compatible API and boto3.
- Register each key in `stored_blobs` before writing the object. Link it to a document version in the tenant transaction. Reconciliation removes old unlinked registry rows and, weekly, old bucket objects missing from the registry.
- Deduplicate by SHA-256 inside a workspace only. Versions begin as `pending`; this phase does not enqueue ingestion.
- Deletion hides the document immediately and creates a tenant job in the same transaction. The worker deletes blob objects and rows idempotently.
- `stored_blobs` is a global identity-exception registry so reconciliation does not need cross-tenant reads. Its minimal grants are separate from tenant document access.
- Every write policy on tenant-owned tables rejects demo workspaces. Demo reads are allowed; corpus seeding needs a separately reviewed privileged path.

## Alternatives considered

Multipart upload, public or presigned object URLs, cross-tenant content deduplication, filesystem-only production storage, and a new storage service.

## Consequences

Uploads use bounded disk rather than memory, and orphan reclamation is eventual after a 24-hour grace period. OCI credentials and private bucket setup are required in production. The 50,000-request monthly OCI Always Free request quota and lack of a download cache remain operational risks. Parsing and ingestion begin in later phases.
