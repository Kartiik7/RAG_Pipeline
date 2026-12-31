# Phase 7 ingestion operations

## Pipeline

Each accepted PDF version and its identifier-only `document.ingest` job are committed in the same tenant transaction. The API sends the private coalesced worker wake only after commit. The worker claims jobs with the existing lease, heartbeat, fencing, and scheduled sweep behavior. There is deliberately no catch-up scan: it would require a cross-tenant read that row-level security forbids. Use the tenant-scoped `scripts/reingest_version.py` command below for a stuck or legacy version.

The worker checks size and SHA-256 while copying the original to a private temporary file, then starts a separate parser process with a scrubbed environment. The child has no database or storage credentials, runs Docling with OCR disabled, and writes bounded JSON for parent-side validation. The first attempt uses the standard table-aware profile; retries use the light profile. Deterministic errors are terminal, while timeout, parser, and resource errors can retry up to three attempts. Successful chunks and parser metadata are committed together in tenant-owned PostgreSQL tables. Phase 7 ends at `chunked`.

## CPU wheels and pinned packages

The worker dependency group pins Docling and its parser stack. `torch` and `torchvision` are exact release pins; `docling-ibm-models` requires `torchvision` and Torch 2.2.2 or newer. The explicit `pytorch-cpu` uv index is restricted to those two packages and marked for Linux x86-64, where PyPI wheels pull CUDA runtime packages even for CPU execution. It supplies the same release numbers with `+cpu` wheels. An approved extension to Linux aarch64 cannot currently be locked while satisfying Docling: the CPU index's newest aarch64 Torch release is 2.0.1 and has no CPython 3.12 wheel, below Docling's minimum. The pinned PyPI aarch64 Torch wheel failed import in the worker image because CUDA libraries were missing. The Arm64 worker therefore remains blocked pending a package compatibility resolution. Windows resolves from PyPI. Every other package resolves from PyPI. The lock file retains artifact hashes, and CI rejects `nvidia-*`, `triton`, or lock indexes beyond PyPI and the explicit CPU index.

| Direct package | Exact pin | PyPI publish date (UTC) | Declared license |
| --- | --- | --- | --- |
| Docling | 2.147.0 | 2026-11-04 | MIT |
| torch | 2.15.0 | 2026-10-28 | Apache-2.0 with bundled third-party licenses |
| torchvision | 0.29.2 | 2026-10-28 | BSD |
| pypdf | 7.2.0 | 2026-11-26 | BSD-3-Clause |
| reportlab | 5.1.3 | 2026-12-01 | BSD-style ReportLab license |

All listed releases predate the 14-day cutoff; `exclude-newer` is set to 2026-12-08. PyTorch CPU-index files use the same release numbers and were published on 2026-10-28. The downloaded Docling model artifacts are CDLA-Permissive-2.0; the pinned BGE tokenizer revision is MIT. Review transitive package licenses when producing a distribution SBOM.

Remove the extra index and its source mapping when PyPI stops shipping CUDA dependencies for CPU use. Keep CPU behavior, architecture resolution, lock hashes, and CI checks intact during that change. Do not mark Arm64 supported until its locked Torch wheel imports without CUDA libraries and passes the worker PDF smoke test. The worker image bakes Docling layout/table artifacts and the pinned BGE tokenizer, uses them offline, and sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` at runtime. Docling model artifacts use CDLA-Permissive-2.0; the BGE tokenizer is MIT licensed. Python dependency licenses and exact package pins are recorded in `backend/pyproject.toml` and `backend/uv.lock`.

## Re-enqueue a version

Run from the repository root using the configured application database URL and the installed backend environment. Supply the workspace tenant UUID and version UUID; the command performs a tenant-scoped lookup and enqueues only that version.

```powershell
uv run --project backend python scripts/reingest_version.py <TENANT_UUID> <VERSION_UUID>
```

The command does not scan tenants or versions. It does not print connection URLs or document content. If `WORKER_WAKE_ADDRESS` is configured, it sends the normal wake after commit; the scheduled queue sweep remains the fallback.

## Local benchmark and image checks

Use only the repository Compose project. Do not put private benchmark PDFs in Git. Run native Windows ingestion checks with the local backend worker environment and container checks against the Compose worker target with model downloads disabled at runtime. The guest page cap is 30; registered workspaces use `INGEST_MAX_PAGES` (default 100). Parse timeout defaults to 300 seconds and thread count to two. Container worker resources are capped at two CPUs and 6 GiB.
