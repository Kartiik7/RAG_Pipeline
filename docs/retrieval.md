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

The BGE registry entry pins the collection model and explicitly uses FastEmbed's `query_embed` method with no query instruction; document chunks use `passage_embed`. The alternate MiniLM embedding entry has the same explicit query method and is intended for collection/model ablations. The cross-encoder is `Xenova/ms-marco-MiniLM-L-6-v2` at revision `be0fb93af24801c30a71ed9d4162120437ec16fd`, loaded by FastEmbed ONNX from baked files. Runtime model downloads are disabled.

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
