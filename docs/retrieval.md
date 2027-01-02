# Retrieval (Phase 9)

Retrieval is an internal service. It does not add a search HTTP route or call an LLM. The caller supplies a `TenantContext`; PostgreSQL remains the visibility authority.

```mermaid
flowchart LR
  Q[Query: NFKC + whitespace + length cap] --> E[Registered query embedder]
  E --> D[Dense prefetch: tenant + searchable]
  Q --> B[BM25 prefetch: tenant + searchable + tenant IDF]
  D --> F[Qdrant RRF or DBSF]
  B --> F
  F --> H[One PostgreSQL tenant transaction: active ready versions]
  H --> R[Optional MiniLM cross-encoder]
  R --> S[Near-duplicate and token/count selection]
  S --> O[Typed chunks, metadata, scores and timings]
```

Both prefetches carry their own tenant and `searchable=true` filter. The fused Qdrant query also carries the filter. Every candidate is hydrated in one query under `tenant_transaction`; missing chunks, deleted documents, inactive/superseded versions, non-ready versions, and tenant disagreements are dropped. Text, title, page spans and section paths come from PostgreSQL, never Qdrant payload. Demo reads use only the resolved demo tenant. Qdrant payload text is untrusted user content; prompt-injection handling belongs to Phase 11.

## Configuration

Defaults are starting points and can be overridden per call with `RetrievalOptions`.

| Setting | Default | Purpose |
| --- | ---: | --- |
| `RETRIEVAL_DENSE_K` | 30 | Dense candidates |
| `RETRIEVAL_BM25_K` | 30 | BM25 candidates |
| `RETRIEVAL_FUSED_K` | 20 | Fused candidates |
| `RETRIEVAL_FINAL_K` | 6 | Maximum returned chunks |
| `RETRIEVAL_CONTEXT_TOKENS` | 3000 | Approximate token budget |
| `FUSION_METHOD` | `rrf` | `rrf` or `dbsf` |
| `RRF_K` | unset | Qdrant default when unset |
| `RRF_WEIGHTS` | unset | Optional dense/BM25 weights |
| `RERANKER` | `minilm` | Provisional `minilm` or `none` |
| `RERANK_MAX_CANDIDATES` | 20 | Candidates passed to cross-encoder |
| `RETRIEVAL_TIMEOUT_SECONDS` | 10 | Overall request deadline |
| `RETRIEVAL_CONCURRENCY` | 2 | Concurrent CPU-bound retrieval work |
| `RETRIEVAL_BUSY_WAIT_SECONDS` | 2 | Semaphore wait limit |
| `QUERY_MAX_CHARS` | 1000 | Normalized query limit |

Dense-only and BM25-only modes are supported for ablations. A timeout, unavailable Qdrant/PostgreSQL, or failed prefetch returns a typed failure; partial hybrid results are not returned. Reranker failure keeps fused order and reports `reranker_skipped=true`, `degraded=true`, with a warning containing only the exception class.

## Models and known tokenization behavior

The BGE registry entry pins the collection model and explicitly uses FastEmbed's `query_embed` method with no query instruction; document chunks use `passage_embed`. The alternate MiniLM embedding entry has the same explicit query method and is intended for collection/model ablations. These conventions were checked against installed FastEmbed 0.10.0 source: `fastembed/text/onnx_embedding.py` (model descriptions), `fastembed/text/text_embedding.py` (`query_embed`/`passage_embed`), and this repo's `indexing/embeddings.py` (`FastEmbedder._embed`). FastEmbed describes BGE prefixes as “not so necessary”; this implementation uses none. It describes `sentence-transformers/all-MiniLM-L6-v2` prefixes as “not necessary”; this implementation uses none. The cross-encoder is `Xenova/ms-marco-MiniLM-L-6-v2` at revision `e746e4abf0750f080e1e996a20dfcb32482661f2`, loaded by FastEmbed ONNX from baked files as a query/document pair scorer. Runtime model downloads are disabled.

The full-text tokenizer is Qdrant's word tokenizer, so hyphenated identifiers such as `INV-2041` are split into words. This is a known Phase 8 behavior, not exact identifier matching. Measure the `INV-2041` versus `INV-2099` look-alike case on local Qdrant before relying on exact-ID search. The current test suite covers tenant isolation and BM25 corpus scoping; the purpose-built identifier behavior check remains a gap until real Qdrant is available.

## Local developer tools

Run from `backend/` with local `.env` and migrated local PostgreSQL/Qdrant. Never use a production or Cloud endpoint for these commands.

```powershell
uv run --locked -m rag_platform.retrieval.search --tenant <workspace-uuid> "question"
uv run --locked -m rag_platform.retrieval.search --tenant <workspace-uuid> --mode bm25 --reranker none "question"
uv run --locked -m rag_platform.retrieval.benchmark --tenant <workspace-uuid> .data/retrieval-queries.jsonl
```

The CLI prints IDs, pages, sections, scores and diagnostics. Chunk text is printed only with explicit `--show-text`. Benchmark output contains stage p50/p95/max, concurrency 1/2/4 outcomes and process peak memory; it sets `EMBEDDING_THREADS=2` and emits no query or chunk text.

Create the query file locally from documents in `fixtures-private/`; do not commit it. One JSON object per line:

```json
{"query":"What is the stated retention period?"}
{"query":"Which team owns incident response?"}
```

Only use questions whose supporting answer is known in the local documents. Query-file content is not logged or printed. Fixture benchmark and the real-process smoke require local fixture files and local Docker services; results are recorded here only after they run.

## Phase 10 ablations

Use `RetrievalOptions` to compare dense, BM25 and hybrid modes; RRF defaults, RRF `k`/weights and DBSF; `minilm` and `none`; and candidate/context limits. Keep the same labelled query file and corpus, then compare the diagnostics' stage times, candidate counts, rerank scores and returned page relevance. Phase 10 owns the labelled evaluation and any decision to change provisional defaults.

## Verification status

The real-process upload/search/delete smoke, real reranker marker, clean-install matrix, API image offline-start check, full local Qdrant suite, and fixture benchmark are **not run**. Docker Desktop is unavailable on this machine, so local Qdrant and image checks cannot run here. The real embedding marker was attempted and failed because the local model manifest predates the newly recorded query convention; refreshing it was blocked by host network permission (`WinError 10013`) when reaching Hugging Face. No Neon or Qdrant Cloud request was made; Cloud is not configured.

### Reranker snapshot pin

The first reranker revision (`be0fb93af24801c30a71ed9d4162120437ec16fd`) contains repository metadata but not the model files FastEmbed requires. The pin now targets `e746e4abf0750f080e1e996a20dfcb32482661f2`, where the expected `onnx/model.onnx` is present. If downloading this revision still reports an incomplete snapshot, the downloader now names the missing expected file; do not weaken verification or substitute another model source. See the [pinned model revision](https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/tree/e746e4abf0750f080e1e996a20dfcb32482661f2).

### Local embedding manifest refresh

The stale file is the ignored local artifact `backend/.data/models/embedding/manifest.json`. It records the BGE model name, repository, revision `aa8f8b060edb00e03bfdd08813a2949946c8ba55`, dimension, token limit, license and hashes for the model files. Its revision and file set match the current catalog; it was created before Phase 9 added the query convention fields, so it lacks `query_instruction` and `query_method`. The current verifier requires `query_instruction=""` and `query_method="query_embed"`. The test fails at manifest validation before loading or evaluating the model. This is a metadata-schema staleness, not evidence that the model binary or expected answer is wrong.

On a machine with Hugging Face access, from `backend/` run exactly:

```powershell
uv run --locked --group worker python scripts/download_embedding_model.py .data/models/embedding
uv run --locked --group worker pytest -m embed -rs -p no:cacheprovider
```

The downloader resolves the same pinned repository/revision, recalculates file hashes, writes the manifest using `_manifest_payload` in `src/rag_platform/indexing/embeddings.py`, and runs an offline embedding smoke. The generator in this checkout already writes both new fields, so no source change is needed. If a refreshed manifest still lacks either field, first confirm the command used this Phase 9 checkout; if the generator itself lacks them, fix `_manifest_payload` and the matching `verify_model_manifest` checks together, then regenerate. Do not hand-edit the ignored manifest or weaken the failing test.

## Closing-pass test mapping

Status refers to commands run in this workspace. “Never run” means required real-dependency coverage has not passed here.

| Phase 9 test row | Test mapping | Status / gap |
| --- | --- | --- |
| Query handling | `test_query_normalization_and_limits` | Passed in unit run; no explicit log-capture assertion for query rejection. |
| Query embedding | `test_registered_embedding_models_have_explicit_query_conventions`; `test_real_query_embedding_ranks_its_paraphrased_source_first` | Registry unit test passed. Real test failed at manifest validation before inference; refresh blocked by host network. Collection mismatch lacks a dedicated service test. |
| Dense and BM25 | `test_retrieval_modes_tenant_filter_and_tenant_bm25_statistics` | Never run here; local Qdrant unavailable. Exact-term/stemming and look-alike ID ranking are not asserted. |
| Fusion | `test_retrieval_modes_tenant_filter_and_tenant_bm25_statistics` | Never run here. Mode limits and DBSF presence are checked, but no observable RRF `k`/weight ranking change is asserted. |
| Isolation | `test_retrieval_modes_tenant_filter_and_tenant_bm25_statistics` | Never run here. It covers tenant filters, BM25 score stability and `searchable=false`; demo scope and per-prefetch spy assertions are missing. |
| PostgreSQL gate | `hydrate_candidates` | No direct test for deleted, superseded, non-ready, missing, payload-tenant mismatch, order, or DB-sourced metadata. Never run. |
| Reranking | `test_reranker_pair_truncation_is_bounded`; `test_real_minilm_reranks_relevant_chunk_first` | Truncation unit test passed. Real reranker never run: model absent and HF access blocked. Failure-degrade/log-capture test missing. |
| Context selection | `test_context_selection_deduplicates_and_respects_budget` | Passed in unit run. |
| Concurrency and limits | `RetrievalOptions.validate`; `RetrievalService._cpu_call` | Semaphore, busy, per-stage timeout, Qdrant-down and liveness tests are missing; never run. |
| Logs | No test currently | Never run; log-capture coverage is missing. |
| Images and installs | `test_retrieval_and_api_import_without_worker_only_packages`; CI `api-runtime-smoke` | Import-leak subprocess passed after blocking ONNX and importing both handler parents. All five fresh Python CI syncs failed at package download due WinError 10013; API image check not run (Docker unavailable). |
| Neon | None | Not run: no Neon access was authorized or configured for this closing pass. |

### Checklist for the local closing pass

- [ ] From `backend/`, refresh the embedding snapshot with `uv run --locked --group worker python scripts/download_embedding_model.py .data/models/embedding`; then run `uv run --locked --group worker pytest -m embed -rs -p no:cacheprovider`.
- [ ] Download and smoke the reranker: `uv run --locked --group dev python scripts/download_reranker_model.py .data/models/reranker`; then `uv run --locked --group dev pytest -m rerank -rs -p no:cacheprovider`.
- [ ] Start only this repository's Compose services, then run `uv run --locked --group worker pytest -m qdrant -rs -p no:cacheprovider` and the real API/worker upload-search-delete smoke with local fixture PDFs.
- [ ] Put fixture-derived, non-sensitive questions in ignored `.data/retrieval-queries.jsonl`, then run `uv run --locked --group worker python -m rag_platform.retrieval.benchmark --tenant <workspace-uuid> .data/retrieval-queries.jsonl`.
- [ ] Run the API image smoke and record API/worker image sizes from CI or Docker.
- [ ] Run each Python CI job in its own fresh `.venv-ci-<job>` using the `uv sync --locked --group ...` line shown in `.github/workflows/ci.yml`; remove each environment afterward.
- [ ] Add and run missing PostgreSQL hydration, concurrency/timeout, log-content, exact-identifier, and observable RRF-parameter tests before closing all section 5 gaps.
- [ ] Do not run Neon or Qdrant Cloud checks unless separately authorized; Qdrant Cloud remains not configured.

### Fresh Python CI install results

For each Python CI job, I set `UV_PROJECT_ENVIRONMENT=.venv-ci-<job>`, ran its exact `uv sync --locked --group ...` command using the repo-local cache, then removed that environment. Every sync failed before its job commands because package downloads were denied by the host (`WinError 10013`). No `.venv-ci-*` directory remains.

| Job | Sync attempted | Result |
| --- | --- | --- |
| `db-tests` | `uv sync --locked --group worker` | Failed fetching a worker dependency (`setuptools` through torch); provisioning, migrations and db tests not run. |
| `quality` | `uv sync --locked --group worker` | Failed fetching `httpcore2` through FastEmbed; lock policy, Ruff, mypy and pytest job commands not run in the fresh env. |
| `index-tests` | `uv sync --locked --group worker` | Failed fetching `psycopg-binary`; Qdrant tests not run. |
| `ingestion-tests` | `uv sync --locked --group worker` | Failed fetching `docling-parse`; model download and ingest/embed commands not run. |
| `reranker-tests` | `uv sync --locked --group dev` | Failed fetching `moto`; reranker download/test commands not run. |
| `frontend` | npm, no uv group | Not run; clean `npm ci` needs network. |
| `api-runtime-smoke`, `image`, `worker-import-smoke` | Docker Buildx | Not run; Docker Desktop daemon unavailable. |
| `secrets` | Gitleaks download | Not run; pinned binary download needs network. |

The import-leak test did run separately in the existing `.venv` after the required additions: `python -m pytest tests/test_retrieval.py -m unit -k import_without_worker_only_packages -q -p no:cacheprovider` — **1 passed**.

On this Windows machine, pytest's default `%LOCALAPPDATA%\Temp\pytest-of-<user>` was denied by the OS. Use a repository-local base temp directory for the full suite and each marker: append `--basetemp=.pytest-tmp-phase9` to the pytest command from `backend/`. The directory is ignored by `.gitignore`. The provider-settings tests now clear OAuth values from the loaded `.env`; the production app test supplies its required HTTPS Qdrant URL and key explicitly.

## Dependencies, licenses and Phase 10 hooks

No Python package or version was added in Phase 9. Existing `fastembed==0.10.0` and `qdrant-client==1.20.1` moved from worker-only to project dependencies so the API can retrieve. Both are Apache-2.0. Docling, PyTorch and torchvision stay worker-only. The embedding artifacts are BGE-small (`BAAI/bge-small-en-v1.5`, MIT) and the optional MiniLM embedding alternative (`sentence-transformers/all-MiniLM-L6-v2`, Apache-2.0). The cross-encoder is `Xenova/ms-marco-MiniLM-L-6-v2`, revision `be0fb93af24801c30a71ed9d4162120437ec16fd`, Apache-2.0. Package pins did not change and the existing 14-day lock cutoff remains active; model revisions are immutable pins.

For Phase 10, use `RetrievalOptions` to compare hybrid/dense/BM25; RRF default, RRF `k`/weights and DBSF; MiniLM/none; candidate depths; and final chunk/token budgets. Keep fixture-derived labelled queries local. Run each option set through `RetrievalService.retrieve` on the same tenant and corpus, compare supporting pages, then compare `RetrievalDiagnostics` counts, per-stage timings and reranker degradation flags. Benchmark concurrency 1/2/4 separately from relevance. Do not add generation, prompts, citations, abstention, traces or an HTTP endpoint in Phase 9.
