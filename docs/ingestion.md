# Phase 7 ingestion operations

## Pipeline

Each accepted PDF version and its identifier-only `document.ingest` job are committed in the same tenant transaction. The API sends the private coalesced worker wake only after commit. The worker claims jobs with the existing lease, heartbeat, fencing, and scheduled sweep behavior. There is deliberately no catch-up scan: it would require a cross-tenant read that row-level security forbids. Use the tenant-scoped `scripts/reingest_version.py` command below for a stuck or legacy version.

The worker checks size and SHA-256 while copying the original to a private temporary file, then starts a separate parser process with a scrubbed environment. The child has no database or storage credentials, runs Docling with OCR disabled, and writes bounded JSON for parent-side validation. The first attempt uses the standard table-aware profile; retries use the light profile. Deterministic errors are terminal, while timeout, parser, and resource errors can retry up to three attempts. Successful chunks and parser metadata are committed together in tenant-owned PostgreSQL tables. Phase 7 records `chunked`; Phase 8 resumes from that state, embeds the stored contextualized strings and publishes the version to `ready`.

The embedding model is baked into the worker image and loaded offline. Qdrant writes use deterministic point IDs and tenant-scoped filters. PostgreSQL activates a version only after Qdrant verifies its point count; the previous version remains active through that transaction and is retired afterward. See [Indexing and publishing](indexing.md) for the retry protocol, fixed error codes, local checks and recovery commands.

The Linux aarch64 worker's pinned Torch import was verified in the emulated image (`2.10.0+cpu`, CUDA unavailable). The offline Docling PDF parse did not complete under emulation and is **unverified until real Arm hardware (E1)**. Do not treat the import check as evidence that Arm parsing works.

## CPU wheels and pinned packages

The worker dependency group pins Docling and its parser stack. `torch==2.10.0` and matching `torchvision==0.25.0` satisfy `docling-ibm-models==4.0.5` and were published on PyPI on 2026-01-21, well before the 14-day cutoff. The explicit `pytorch-cpu` uv index is restricted to those packages on Linux x86-64, where PyPI wheels bring CUDA runtime dependencies into CPU environments; the index supplies the same release numbers with `+cpu` wheels. Linux aarch64 and Windows use PyPI. The PyPI Torch 2.10.0 aarch64 wheel is 145,996,088 bytes and works without CUDA; its NVIDIA dependencies are x86-64-only. PyPI Torch 2.11 and later aarch64 wheels are CUDA-linked and require `nvidia-*` and `triton` on Linux, so Torch is capped below 2.11. Remove that cap only after verifying a CPU-only aarch64 source for a newer Torch. Remove the extra index when PyPI stops shipping CUDA dependencies for CPU use. All other packages resolve from PyPI. `uv.lock` retains hashes, and CI rejects other indexes and any `nvidia-*` or `triton` package.

Phase 8 adds pinned worker-only `fastembed==0.10.0` and `qdrant-client==1.20.1`. The BGE-small ONNX model revision and artifact hashes are recorded in the worker image. Both the model and runtime are offline at worker start; no user-supplied model files are loaded. The model remains a configurable provisional default pending E4.

| Direct package | Exact pin | PyPI publish date (UTC) | Declared license |
| --- | --- | --- | --- |
| Docling | 2.147.0 | 2026-11-04 | MIT |
| torch | 2.10.0 | 2026-01-21 | Apache-2.0 with bundled third-party licenses |
| torchvision | 0.25.0 | 2026-01-21 | BSD |
| pypdf | 7.2.0 | 2026-11-26 | BSD-3-Clause |
| reportlab | 5.1.3 | 2026-12-01 | BSD-style ReportLab license |

All listed releases predate the 14-day cutoff; `exclude-newer` is set to 2026-12-08. PyTorch CPU-index files use the same release numbers; their lock hashes are retained. The downloaded Docling model artifacts are CDLA-Permissive-2.0; the pinned BGE tokenizer revision is MIT. Review transitive package licenses when producing a distribution SBOM.

Remove the extra index and its source mapping when PyPI stops shipping CUDA dependencies for CPU use. Keep CPU behavior, architecture resolution, lock hashes, and CI checks intact during that change. The Linux aarch64 worker must pass the locked Torch import and offline PDF smoke checks in CI. The worker image bakes Docling layout/table artifacts and the pinned BGE tokenizer, uses them offline, and sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` at runtime. Docling model artifacts use CDLA-Permissive-2.0; the BGE tokenizer is MIT licensed. Python dependency licenses and exact package pins are recorded in `backend/pyproject.toml` and `backend/uv.lock`.

## Re-enqueue a version

Run from the repository root using the configured application database URL and the installed backend environment. Supply the workspace tenant UUID and version UUID; the command performs a tenant-scoped lookup and enqueues only that version.

```powershell
uv run --project backend python scripts/reingest_version.py <TENANT_UUID> <VERSION_UUID>
```

The command does not scan tenants or versions. It does not print connection URLs or document content. If `WORKER_WAKE_ADDRESS` is configured, it sends the normal wake after commit; the scheduled queue sweep remains the fallback.

## Windows worker troubleshooting

The Windows worker uses `SelectorEventLoop` so asynchronous psycopg connections work. That loop does not implement asyncio subprocess transports. The ingestion runner therefore starts and waits for the isolated child with `subprocess.Popen` through `asyncio.to_thread`; do not replace this with `asyncio.create_subprocess_exec`. On timeout, Windows terminates the child and descendants with `taskkill /T /F`; Linux uses a process group.

If an ingestion job fails, inspect its fixed error code and version state. A final unexpected parser exception records `failed` with `parse_failed` instead of leaving the version in `processing`. For an older stuck version, use the tenant-scoped re-enqueue command above, then check the resulting version state. The stand-in runner tests use the selector loop and need no Docling model files.

## Local benchmark and image checks

Use only the repository Compose project. Do not put private benchmark PDFs in Git. Run native Windows ingestion checks with the local backend worker environment and container checks against the Compose worker target with model downloads disabled at runtime. The guest page cap is 30; registered workspaces use `INGEST_MAX_PAGES` (default 100). Parse timeout defaults to 300 seconds and thread count to two. Container worker resources are capped at two CPUs and 6 GiB.
