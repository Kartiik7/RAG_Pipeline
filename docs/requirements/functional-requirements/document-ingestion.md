# Functional Requirements — Document Ingestion

**Document ID:** FR-INGEST-001  
**Version:** 0.1  
**Status:** Draft — Under Development  
**Parent:** `../system-requirements.md`

## 1. Purpose and scope

This document defines the asynchronous pipeline that validates, parses, chunks, embeds, indexes, and verifies uploaded PDFs.

V1 accepts text-based English PDF documents. OCR and scanned/image-only PDFs are not supported. Docling is the primary document-processing framework; Docling HybridChunker is the approved chunking direction. `pypdfium2` is a supporting component within the Docling processing flow, not an independent raw-text fallback into HybridChunker.

## 2. Functional requirements

### ING-001 — Validate uploaded PDF
**Priority:** Must

The system shall validate a PDF before starting document processing.

**Acceptance criteria**
- The system checks that the upload is a supported PDF.
- Corrupt, encrypted/password-protected, malformed, or unsupported PDFs are rejected or marked with a clear failure reason according to the final validation policy.
- Configured file-size and page-count limits are enforced.
- Validation does not rely only on the filename extension.
- Rejected files do not become queryable.

### ING-002 — Create asynchronous ingestion job
**Priority:** Must

The system shall create a background ingestion job for each accepted upload.

**Acceptance criteria**
- Job creation is associated with the document and tenant.
- The upload response does not wait for the full parsing and indexing pipeline.
- Job status is persisted in PostgreSQL.
- A document is not marked completed merely because a job was created.

### ING-003 — Parse PDF content
**Priority:** Must

The system shall use the approved Docling processing flow to extract structured content from supported PDFs.

**Acceptance criteria**
- Text and relevant document structure are extracted where available.
- Page provenance is retained for citation generation.
- Parsing failures are recorded against the document/job.
- Unsupported content is not silently represented as successfully extracted text.
- Processing output is associated with the correct document and tenant.

### ING-004 — Chunk document content
**Priority:** Must

The system shall divide parsed document content into retrieval-ready chunks using Docling HybridChunker and approved document-aware rules.

**Acceptance criteria**
- Chunking preserves useful structural context where available.
- Chunk records retain document and page provenance.
- Chunk size and overlap behaviour are configurable or explicitly specified in technical design.
- Empty or unusable chunks are not indexed.
- Chunk identifiers are stable enough to support idempotent reprocessing, subject to the chosen versioning strategy.

### ING-005 — Generate embeddings
**Priority:** Must

The system shall generate vector embeddings for eligible chunks using the configured embedding model.

**Acceptance criteria**
- The embedding model and its version are recorded with indexing metadata.
- Embedding generation failures are recorded and retryable where appropriate.
- The system validates vector dimensions and rejects incompatible vectors.
- V1 must support CPU-based development and execution.
- BGE-small-en-v1.5 is provisional; benchmark results may justify an alternative such as E5-small.

### ING-006 — Index chunks
**Priority:** Must

The system shall index processed chunks in Qdrant for retrieval.

**Acceptance criteria**
- Indexed points include tenant and document filter metadata.
- Dense vectors are stored using the configured collection/schema.
- Full-text/BM25 indexing follows the selected Qdrant approach.
- Indexing is performed in a way that supports retry without uncontrolled duplicate points.
- Indexing failures prevent the document from being marked completed.

### ING-007 — Verify ingestion completion
**Priority:** Must

The system shall verify that all required ingestion stages have completed before making a document queryable.

**Acceptance criteria**
- Required parsing, chunking, embedding, and indexing stages are complete.
- Expected indexed chunk counts or equivalent integrity checks are recorded.
- Only verified documents receive the completed/queryable state.
- Failed verification leaves the document unavailable for retrieval and records a diagnostic status.

### ING-008 — Retry failed jobs
**Priority:** Must

The system shall support controlled retries for transient ingestion failures.

**Acceptance criteria**
- Retryable and non-retryable failure categories are distinguished.
- Retry attempts are bounded by a configurable policy.
- Repeated processing does not create uncontrolled duplicate records or vector points.
- Exhausted jobs are marked failed and visible to authorized operators.
- Retry behaviour is safe after worker interruption.

### ING-009 — Recover interrupted jobs
**Priority:** Must

The system shall recover jobs left incomplete by worker or process interruption.

**Acceptance criteria**
- Jobs have a persisted state and sufficient timestamps/lease information to detect stale work.
- A recovery process can identify jobs that are no longer actively processed.
- Recovered jobs resume or restart from a safe stage.
- Two workers must not concurrently finalize the same job without coordination.

### ING-010 — Delete ingestion artifacts
**Priority:** Must

The system shall remove ingestion artifacts when a document is deleted.

**Acceptance criteria**
- Chunk metadata and vector points associated with the document are removed.
- Pending jobs are cancelled or made unable to publish further artifacts.
- Late-arriving worker results cannot restore a deleted document to a queryable state.
- Cleanup failures are tracked and retried.

## 3. Job processing model

V1 uses a PostgreSQL-backed job queue. Celery and Redis are not required in V1.

The technical design must specify job claiming/locking, leases, retry scheduling, idempotency keys, worker concurrency, stale-job recovery, and transaction boundaries.

## 4. Failure scenarios

- Object storage unavailable
- PDF parsing failure
- Empty or unusable extraction
- Chunking exception
- Embedding model unavailable or out of memory
- Qdrant unavailable
- Partial indexing
- Worker crash or restart
- Document deleted while processing
- Model/version change during reprocessing

## 5. Open decisions

- Maximum file size and page count
- Chunk token/character target and overlap
- Retry count, backoff, and timeout values
- Worker concurrency and resource limits
- Reprocessing and model-version migration policy
- Exact rules for encrypted, malformed, and image-only PDFs
