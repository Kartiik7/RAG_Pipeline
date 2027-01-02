# Architecture Decision Records

Do not rewrite an accepted decision: add a new record that supersedes it. Provisional records are settled by the experiments in section 12 of the system architecture.

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](0001-modular-monolith.md) | Modular monolith, API and worker | Accepted |
| [0002](0002-parsing-docling.md) | Docling and one chunking path | Accepted |
| [0003](0003-embeddings-bge-small.md) | bge-small or E5-small | Provisional (E4) |
| [0004](0004-qdrant-over-pgvector.md) | Qdrant over pgvector | Accepted |
| [0005](0005-bm25-full-text.md) | Full-text BM25, per-tenant statistics | Accepted |
| [0006](0006-reranker-minilm.md) | Reranking | Provisional (E5) |
| [0007](0007-postgres-job-queue.md) | PostgreSQL job queue | Accepted |
| [0008](0008-llm-adapter-citations.md) | LLM adapter and citations | Accepted |
| [0009](0009-tenancy-and-auth.md) | Tenancy and auth | Accepted |
| [0010](0010-hosting-oracle.md) | Oracle hosting, same origin | Accepted |
| [0011](0011-observability-evaluation.md) | Observability and evaluation | Accepted |
| [0012](0012-fusion-rrf.md) | RRF fusion | Provisional (E6) |
| [0013](0013-v1-scope.md) | Version 1 scope | Accepted |
| [0014](0014-oci-object-storage.md) | OCI Object Storage | Accepted |
| [0015](0015-database-access-toolchain.md) | Database access toolchain | Accepted |
| [0016](0016-authentication-and-session-design.md) | Authentication and session design | Accepted |
| [0017](0017-frontend-stack.md) | Frontend stack | Accepted |
| [0018](0018-job-queue-and-worker-design.md) | Job queue and worker design | Accepted |
| [0019](0019-document-storage-and-lifecycle.md) | Document storage and lifecycle | Accepted |
| [0020](0020-ingestion-pipeline.md) | Isolated PDF ingestion and PostgreSQL chunks | Accepted |
| [0021](0021-indexing-and-publishing.md) | Tenant-scoped Qdrant indexing and atomic publication | Accepted |
| [0022](0022-retrieval-pipeline.md) | Tenant-safe retrieval pipeline | Accepted (model, reranker and fusion provisional) |
