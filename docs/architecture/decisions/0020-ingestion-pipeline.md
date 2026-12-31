# ADR 0020: Isolated PDF ingestion and PostgreSQL chunks

**Status:** Accepted  
**Date:** 2026-12-28

## Context

Phase 6 stores private PDF originals and creates pending document versions. Phase 7 must parse those versions into page-accurate chunks without giving the API or worker broader cross-tenant database access. Parsing untrusted PDFs also needs isolation from the worker process and its credentials.

## Decision

- Use Docling with OCR disabled and two profiles: standard for the first attempt, then light for retries. Both profiles feed the same Docling `HybridChunker` baseline and minimal invariant-enforcing rules.
- Run parsing and chunking in a child process with a minimal credential-free environment, bounded input/output, a wall-clock timeout, and platform-appropriate process-tree termination. Validate all child output in the parent.
- Keep tokenizer choice configurable because ADR 0003's embedding model is provisional. Record tokenizer identity and revision, parser and chunker versions, profile, page count, and chunk count on each processed version.
- Store chunks in PostgreSQL under tenant-owned, forced RLS. Reads remain transaction-tenant scoped. Write policies reject demo workspaces. The cross-tenant worker policy set remains exactly `{jobs}`.
- Enqueue an identifier-only `document.ingest` job in the tenant transaction that creates the version, and wake the worker only after commit. Do not build a cross-tenant catch-up scan for pending versions; RLS forbids that access. Operators re-enqueue a specific version through `scripts/reingest_version.py`.
- Treat deterministic content errors as permanent failures with fixed codes. Retry transient parser/resource failures up to the job attempt limit, using the light profile on later attempts.
- End Phase 7 at the `chunked` version state. Embedding, indexing, retrieval, activation, and UI work remain later phases.
- Keep Docling in the worker dependency group and image only. Build model and tokenizer artifacts into the worker image and run it offline. Keep the API target free of Docling and PyTorch.
- Use `https://download.pytorch.org/whl/cpu` as an explicit uv index only for `torch` and `torchvision`, marked for Linux x86-64. PyPI's x86-64 wheels currently bring CUDA dependencies into CPU-only environments; the explicit index supplies same-version `+cpu` wheels. An approved extension to Linux aarch64 was investigated but cannot be resolved with the current Docling pin: the CPU index's newest aarch64 Torch release is 2.0.1 and lacks a CPython 3.12 wheel, while `docling-ibm-models==4.0.5` requires `torch>=2.2.2`. The pinned PyPI aarch64 Torch wheel also fails import in the worker image because CUDA libraries are missing. Therefore this ADR does not claim a usable Arm64 worker. Windows continues to resolve from PyPI. All other packages remain on PyPI, with exact pins and lock hashes. Remove the x86-64 index mapping when PyPI stops shipping CUDA dependencies for CPU use; any later aarch64 mapping must keep the same CPU-only and Docling-compatibility requirements.

## Consequences

Version creation and ingestion scheduling are atomic, so a committed version has a corresponding job without requiring a cross-tenant scan. A lost wake is recovered by the existing queue sweep; an old or stuck version needs an explicit tenant-scoped re-ingest command. Chunk replacement and version metadata updates must be idempotent and committed together. The worker image is larger than the API image and needs build-time model downloads; runtime model access is disabled.

## Alternatives considered

- Scanning all pending versions: rejected because it requires a cross-tenant read forbidden by RLS.
- Parsing in the API or worker process: rejected because native PDF libraries and untrusted input must not share the long-lived process or its credentials.
- Hosted parsing or OCR: rejected because document content would leave the system and OCR is outside the English text-PDF scope.
- Separate chunk storage or a new queue service: rejected because PostgreSQL remains the source of truth and the existing durable job queue is sufficient.
