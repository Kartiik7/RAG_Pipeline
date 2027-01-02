# ADR 0022: Tenant-safe retrieval pipeline

**Status: Accepted.** The model, reranker and fusion choices remain provisional under ADRs 0003, 0006 and 0012.

## Decision

Retrieval is an internal Phase 9 service. It embeds a normalized query with the collection's registered model, sends tenant-filtered dense and full-text BM25 prefetches to Qdrant, fuses candidates in Qdrant, and rechecks every candidate in PostgreSQL under the caller's `tenant_transaction`. PostgreSQL supplies returned text and metadata and admits only chunks belonging to a non-deleted document's active `ready` version.

RRF is the default fusion; RRF parameters and DBSF are configurable for ablations. Dense-only and BM25-only modes are supported. MiniLM cross-encoder reranking is the provisional default and can be disabled. Context selection removes near duplicates and applies chunk and token budgets. CPU model work runs off the event loop behind a bounded semaphore. Models are baked into the API image and loaded offline.

The BGE model uses FastEmbed's `query_embed` query path with an empty query instruction; passages use `passage_embed`. The registered MiniLM cross-encoder uses the pinned ONNX snapshot documented in `docs/retrieval.md`. A mismatch between the configured model and collection is an `index_mismatch` error.

There is no HTTP search or question endpoint, migration, generation, prompt, citation, abstention, trace, or UI work in Phase 9. Phase 11 may wire the internal service into question answering. Phase 10 can compare model, fusion, reranker, candidate depths and context limits through per-call options and diagnostics without changing this service contract.

## Consequences

Qdrant filters are mandatory on every prefetch and fused query; BM25 statistics use the same tenant's searchable corpus. Qdrant payload is only a candidate source and never the visibility authority. Hydration is one PostgreSQL query per request. A reranker failure preserves fused ordering and sets a degraded diagnostic.

The API image gains the already-approved Phase 8 `fastembed` and `qdrant-client` pins plus model artifacts, while remaining free of Docling, PyTorch and Transformers. Retrieval latency and model memory must be measured locally before tuning defaults.

## Revisit

Phase 10 evaluates the provisional embedding model, MiniLM reranker and fusion choices on a labelled set. A model change requires a new collection and explicit alias switch.
