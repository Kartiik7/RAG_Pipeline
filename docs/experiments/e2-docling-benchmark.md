# E2 Docling benchmark

## Run conditions and results

Native Windows run, pinned local Docling artifacts, `INGEST_NUM_THREADS=2`, 300 second parse timeout and 100 page cap. Fixture names below are aliases; see the private fixture manifest for the corresponding files. Peak RSS is MiB. Token statistics are min / median / p95 / max / mean per chunk. Failure and precheck cases have no chunks or peak measurement.

| Fixture | Profile | Result/pages | Seconds (s/page) | Peak MiB | Chunks | Tokens min/median/p95/max/mean |
|---|---|---:|---:|---:|---:|---|
| corrupt PDF | standard | corrupt_pdf / 0 | 70.70 | — | 0 | — |
| corrupt PDF | light | corrupt_pdf / 0 | 21.75 | — | 0 | — |
| encrypted PDF | standard | encrypted / 0 | 20.99 | — | 0 | — |
| encrypted PDF | light | encrypted / 0 | 21.23 | — | 0 | — |
| repeated furniture only | standard | empty_content / 4 | 59.83 (14.958) | — | 0 | — |
| repeated furniture only | light | empty_content / 4 | 48.54 (12.135) | — | 0 | — |
| 100-page document | standard | parse_timeout / 100 | 310.17 (3.102) | — | 0 | — |
| 100-page document | light | parse_timeout / 100 | 310.14 (3.101) | — | 0 | — |
| 50-page document | standard | ok / 50 | 266.05 (5.321) | 2101 | 200 | 9 / 68.5 / 312 / 398 / 101.96 |
| 50-page document | light | ok / 50 | 260.24 (5.205) | 1406 | 230 | 9 / 56.5 / 246 / 398 / 88.38 |
| non-PDF | standard | corrupt_pdf / 0 | 20.41 | — | 0 | — |
| non-PDF | light | corrupt_pdf / 0 | 20.59 | — | 0 | — |
| 105-page document | standard | too_many_pages / 105 | 20.60 (0.196) | — | 0 | — |
| 105-page document | light | too_many_pages / 105 | 21.96 (0.209) | — | 0 | — |
| scanned PDF | standard | no_text_layer / 1 | 22.47 (22.471) | — | 0 | — |
| scanned PDF | light | no_text_layer / 1 | 21.98 (21.981) | — | 0 | — |
| 25-page tables | standard | parse_timeout / 25 | 310.14 (12.406) | — | 0 | — |
| 25-page tables | light | ok / 25 | 145.11 (5.804) | 1345 | 69 | 10 / 240 / 399 / 400 / 232.61 |
| two-column, 15 pages | standard | ok / 15 | 132.16 (8.811) | 1755 | 47 | 14 / 279 / 397 / 399 / 257.30 |
| two-column, 15 pages | light | ok / 15 | 103.14 (6.876) | 1325 | 40 | 14 / 250 / 387 / 399 / 234.68 |

All 10 fixture roles ran with both profiles. The repeated-furniture-only fixture contains no body text, so Docling correctly returned `empty_content`; a separate real-Docling test includes unique body text and checks that repeated furniture is removed.

## Container build and benchmark status

The worker image builds for Linux amd64 after changing the model-download build step to invoke `/opt/venv/bin/python` (the locked environment). The build downloaded and installed `torch==2.15.0+cpu`; the image size reported by Docker is 4,106,007,978 bytes (about 3.82 GiB). The first build after Docker became available failed after the wheel download with `ModuleNotFoundError: No module named 'docling'`, because the script used system Python. The corrected build completed. Earlier attempts before Docker Desktop was available failed at the missing Docker engine pipe, before any build step. Host GETs of the exact locked x86-64 CPU wheel returned HTTP 200 twice, 209,530,490 bytes each; DNS times were 0.040300s and 0.049984s, total times 38.174572s and 23.772469s. No alternate index was used.

The Linux Arm64 Compose build resolved the pinned PyPI wheels, including the 483,664,949-byte `torch==2.15.0` wheel, but failed while importing Torch in the model-download script: `libcudart.so.13` and `libcublasLt.so.*` were not available. This does not satisfy the requirement that the PyPI Arm64 wheel be CPU-only and usable without NVIDIA packages. The lock still has no `nvidia-*` or `triton` packages. No alternate index or added packages were used. The Arm64 image size is therefore unmeasured. This needs a dependency/platform decision before an Arm64 worker image can be built.

The worker container benchmark at 2 CPUs and 6 GB has not run. Native results are in the table above; do not treat them as container measurements.

## Timeout and page-limit consistency

The 50-page document completed in 266.05 seconds with standard (5.321 s/page) and 260.24 seconds with light (5.205 s/page). Linear extrapolation from those successful runs gives at most 56 standard pages and 57 light pages within 300 seconds. These are estimates, not guarantees: both 100-page runs timed out, and the 25-page table document timed out with standard at 12.406 s/page while light completed. Content shape and profile affect throughput. The 100-page cap and 300-second timeout were left unchanged.

Options for a future decision:

1. **Scale timeout with page count.** Gives valid long documents more time; increases job and lease duration and worker occupancy, and page count still does not predict table complexity well.
2. **Lower the page cap.** Bounds worst-case work more tightly; rejects valid long documents and still does not bound expensive layouts within the cap.
3. **Make light the default.** Reduces runtime and memory in these table and two-column samples; can reduce structural fidelity and changes the current standard-first behavior, so requires quality review.

## Section 5: test mapping and gaps

| Phase 7 area | Evidence | Status / gap |
|---|---|---|
| Identifier-only job payload | `test_ingest_job_accepts_json_uuid_identifiers` | Covered |
| Margin cleanup | `test_repeated_margin_cleanup_removes_only_exact_lines` | Covered; real Docling header/footer case also checks body preservation |
| Child environment isolation | `test_child_environment_does_not_inherit_database_or_cloud_credentials` | Covered |
| PDF prechecks | `test_precheck_rejects_encrypted_and_corrupt_documents`, `test_precheck_enforces_page_limit_and_text_pdf_support` | Covered |
| Real parser page mapping | `test_real_docling_page_accuracy` | Covered locally with pinned real Docling |
| Repeated table headers | `test_real_docling_repeats_table_headers` | Covered locally with pinned real Docling |
| Repeated headers and footers | `test_real_docling_excludes_repeated_headers_and_footers` | Covered locally with pinned real Docling |
| Transaction, RLS, role grants and migration rollback | `pytest -m db` (includes migration 0005 upgrade, downgrade to base, upgrade to head) | Closing-pass rerun was blocked: 32 tests errored on connection timeout to local `127.0.0.1:5432`; no migration ran. The earlier Phase 7 DB run passed 35 tests, but this requested rerun is unverified. |
| Full ingestion retries under worker lease fencing | Existing jobs/lease tests cover the generic job lifecycle | Gap: no end-to-end Docling failure/retry test |
| Bounded worker container resources | Compose configuration declares worker resources | Gap: Docker engine unavailable, so no runtime measurement |

The `ingest` marker contains 8 tests; all 8 ran locally with real Docling artifacts available. The page-accuracy, table-header, and header/footer tests passed. These parser tests skip when pinned local model artifacts are absent in CI. The requested database rerun reported `3 passed, 86 deselected, 32 errors`; every error was a connection timeout to the local PostgreSQL listener, which was not accepting connections. Migration 0005 up/down/up and the database guard tests therefore did not run in this closing pass.

## Schema and grants

| Object | Key schema / RLS | `rag_app` | `rag_worker` |
|---|---|---|---|
| `document_versions` | Parser/profile/chunker metadata, page and chunk counts, processed timestamp; tenant RLS and demo-write rejection | Existing tenant-scoped read/write grants | Tenant-scoped update only for status, failure, parser/chunker metadata, counts, processed and updated timestamps |
| `chunks` | UUID id; `tenant_id`, document/version IDs; chunk index/text/token count; page range; section path/kind; created timestamp. Unique `(version_id, chunk_index)` and checks for nonempty text, positive tokens/pages and allowed kind. `ENABLE` and `FORCE ROW LEVEL SECURITY`. | `SELECT` via `chunks_select`, current tenant | `SELECT`, `INSERT`, `DELETE`; insert/delete require current tenant and non-demo workspace; no update policy or grant |
| Worker job access | Existing job RLS and exact-set cross-tenant exception | Tenant scoped | Only `jobs` has cross-tenant worker access, through explicit policies and scheduling-column grants |

Chunk reads are current-tenant scoped. Chunk writes reject demo workspaces. The worker cannot update chunk rows. The worker's document-version update policy also checks tenant and rejects demo workspaces.

## Security checks

- Parent validates the source file and prechecks encryption, corruption, page count, and text support before parsing.
- Child receives a curated environment and temporary HOME/TEMP paths; database, blob, and cloud credentials are not inherited. Model downloads are offline.
- Child output is bounded and schema-validated. Parsing has a 300-second timeout with process-tree termination, a 100-page cap, two parser threads, and bounded chunk/token settings.
- OCR is disabled. Request, document, and chunk body text are not logged.
- `chunks` has forced tenant RLS, explicit policies and least-privilege grants; write policies reject demo workspaces. Worker cross-tenant access remains limited to `jobs`.
- Dependency lock uses PyPI and the Linux x86-64 CPU wheel index only for the approved CPU packages; locked install is required. The worker lock contains no `nvidia-*` or `triton` packages. Container runtime verification could not run because Docker was unavailable.

## Phase 8 hook points

Successful ingestion writes chunks and sets `document_versions.status = 'chunked'` with parser/chunker metadata and counts in the same tenant context. Phase 8 can consume chunk text, page bounds, and `section_path` for embedding and retrieval indexing. Retrieval should carry tenant and chunk identifiers through filters; activation of indexed versions remains a later lifecycle step. Deleting a document/version cascades SQL chunk deletion; a future vector-index deletion handler must remove external vectors before or alongside the relational cascade.
