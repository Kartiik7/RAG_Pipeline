# System Architecture: Multi-Tenant Document Intelligence Platform

**Status:** Architecturally approved (Phase 1), with provisional choices and deployment prerequisites outstanding · **Date:** 21 December 2026 · **Decisions:** [decisions/](decisions/)

**Evidence labels:** **[V]** checked against official documentation on 21 December 2026 (see [Sources](#13-sources)). **[A]** assumption, estimate or design judgement that still needs testing. **[T]** tested locally on Qdrant 1.20.4 (x86_64) with client 1.20.1, on synthetic data.

## 1. Purpose and limits

Users upload documents, ask questions, and get answers with page-level citations. The project exists to demonstrate measured retrieval quality, tenant isolation and sound operations.

It is **not** a private or enterprise-ready service while it runs on free tiers: the hosted LLM may use submitted content to improve its products **[V]**.

**Version 1 scope (approved):** English, text-based PDFs, up to 20 MB and 100 pages **[A: the caps]**. No OCR or DOCX. Each question is independent: no conversation history and no query rewriting. No answer caching, agents or GraphRAG.

## 2. Approved decisions

| # | Decision | ADR |
| --- | --- | --- |
| 1 | React build and FastAPI served from one Oracle VM, with Caddy as reverse proxy | 0010 |
| 2 | English text-based PDFs only; no OCR or DOCX | 0013 |
| 3 | Oracle Singapore as intended home region, subject to availability | 0010 |
| 4 | Qdrant full-text BM25 with per-tenant statistics; sparse-vector BM25 as fallback | 0005 |
| 5 | Independent questions; no history or rewriting | 0013 |
| 6 | OCI Object Storage for original files | 0014 |
| 7 | Google OAuth, GitHub OAuth and restricted guest access | 0009 |
| 8 | No answer caching | 0013 |

Still provisional: embedding model (0003), reranking (0006) and fusion method (0012).

## 3. High-level architecture

A modular monolith: one codebase, two processes (**API** and **worker**). Solid arrows are synchronous calls; dashed arrows are asynchronous.

```mermaid
flowchart LR
    U["Browser"] -->|HTTPS| C["Caddy: TLS and reverse proxy"]
    C --> S["React static build"]
    C --> A["API process: FastAPI"]
    A --> PG[("PostgreSQL: Neon")]
    A --> Q[("Qdrant Cloud")]
    A --> B[("Object storage")]
    A --> L["LLM adapter: Gemini or Ollama"]
    A -.->|wake signal| W["Worker process"]
    W -.-> PG
    W -.-> B
    W -.-> Q
    A -.->|metrics and logs| M["Grafana Alloy to Grafana Cloud"]
    W -.->|metrics and logs| M
```

### Component responsibilities

| Component | Owns | Must not |
| --- | --- | --- |
| Web SPA | Upload, single-question answering, citation viewer | Hold secrets or choose the tenant |
| Caddy | TLS, static files, reverse proxy on one origin, request size limit, unbuffered streaming | Contain business logic |
| API | Auth, authorization, limits, retrieval, generation, streaming | Parse documents |
| Worker | Parse, chunk, embed, index, delete, re-index | Serve user traffic |
| PostgreSQL | Source of truth and job queue | Store original files |
| Qdrant | Dense and keyword retrieval | Be the only copy of anything |
| Object storage | Original PDFs | Be public |
| LLM adapter | Streaming, usage, error mapping | Retrieve or decide permissions |

Internal modules: `api`, `ingestion`, `retrieval`, `generation`, `storage`, `eval`, `observability`. Interfaces exist only where there are two real implementations or an external dependency to fake in tests: LLM, blob store, parser, retriever.

## 4. Document ingestion

```mermaid
flowchart TD
    A["Upload"] --> B{"Auth, quota, size, file signature OK?"}
    B -->|no| R["Reject with reason"]
    B -->|yes| C["Store original under a random key"]
    C --> D["One DB transaction: document, version, job"]
    D --> E["Return 202 Accepted"]
    D -.->|async| F["Worker claims job"]
    F -.-> G{"Readable, unencrypted, has text layer, within page cap?"}
    G -.->|no| X["FAILED, not retryable"]
    G -.->|yes| H["Parse: Docling standard profile"]
    H -.->|timeout or memory limit| H2["Parse: Docling light profile"]
    H -.-> I["Extract metadata"]
    H2 -.-> I
    I -.-> J["Chunk: HybridChunker and rules"]
    J -.-> K["Embed with bge-small"]
    K -.-> L["Write chunks to PostgreSQL"]
    L -.-> M["Upsert points to Qdrant"]
    M -.-> N{"Counts match?"}
    N -.->|yes| O["Mark points searchable, then make version active"]
    N -.->|no| P["Retry"]
```

- **Validation:** check the file signature, not only the extension. Reject encrypted files and files with no text layer, with a message the user can act on.
- **Parsing:** the standard profile uses layout and table models. The light profile uses the pypdfium backend with table structure off **[A: verify the memory saving on Arm]**. Models are baked into the image, never downloaded at run time.
- **Metadata:** file hash, title, page count, parser profile and version, chunker version, embedding model.
- **Chunking:** tokenizer matches the embedding model. Target 300 to 400 tokens including heading context, under the 512 limit. Keep headings with text and repeat table headers. Each chunk keeps page span and section path.
- **Duplicates:** the same file hash in the same workspace returns the existing document.

**Versioning.** A re-upload creates a new version. The old version stays searchable until the new one is READY, then PostgreSQL switches the active pointer in one transaction.

**Version information.** Every version records the file hash, parser name, version and profile, chunker version and settings, embedding model and revision, and keyword-index configuration. This identifies what needs re-processing after a change.

**Publishing without partial results.** Two independent gates:

1. Points are written with `searchable=false`. Every retrieval filter requires `searchable=true`.
2. Every result is rechecked in PostgreSQL: same tenant, not deleted, READY, and the active version.

The order is: upsert, verify counts, set `searchable=true`, then commit READY and the active pointer in PostgreSQL, then retire the old version's points. A crash between any two steps leaves the previous version in service, and the retried job continues safely.

**Orphaned files.** An object is written before the database transaction, so a crash can strand it. A daily reconciliation job deletes objects that have no database reference and are older than 24 hours **[A]**. Safeguards:

- Development and production use separate buckets.
- The job aborts if the database returns no references, or if the deletion count exceeds a set limit.
- After a database restore it runs in report-only mode first.

The same job removes points and chunk rows left by permanently failed versions.

## 5. Query and retrieval

```mermaid
flowchart TD
    Q["Question"] --> A["Auth, rate limit, length cap"]
    A --> B["Resolve tenant from session"]
    B --> C["Normalize and embed this question only"]
    C --> D["Qdrant: dense top 30, tenant and searchable filter"]
    C --> E["Qdrant: BM25 top 30, same filter and tenant statistics"]
    D --> F["Fusion: RRF, provisional"]
    E --> F
    F --> G["Hydrate from PostgreSQL: drop deleted or inactive"]
    G --> H["Rerank top 20, provisional"]
    H --> I{"Enough evidence?"}
    I -->|no| N["Reply: not found in your documents"]
    I -->|yes| J["Select up to 6 chunks within token budget"]
    J --> K["Build prompt with source IDs"]
    K --> L["Stream from LLM adapter"]
    L --> M["Validate source markers in the stream"]
    M --> O["Send answer and citation metadata"]
    O -.->|async| T["Write trace and usage"]
```

All numbers are starting values **[A]**, fixed by the evaluation in section 12.

- **Preprocessing:** whitespace and Unicode normalization and a length cap. No history or query rewriting. The interface should tell users to ask complete questions.
- **Fusion:** one Qdrant query with two prefetches and RRF.
- **Filters:** set the tenant and searchable filter on every prefetch, and use the same filter as the BM25 statistics corpus. Do not rely on a top-level filter alone.
- **Context selection:** remove near-duplicates, keep reranker order, cap the context at about 3,000 tokens.
- **Abstention:** threshold on the reranker score, calibrated on unanswerable questions. With the reranker off, rely on the prompt instruction only.

### Generation

**Provider abstraction.** One operation: stream a completion from messages and limits, returning text, token usage and a typed error (quota, timeout, refused, unavailable). Adapters: Gemini and Ollama. No automatic cross-provider fallback. Model ID is configuration.

**Prompt construction.** Fixed rules, then delimited sources labelled `S1` to `S6` with document title and page, then the question. Sources are declared to be data, not instructions.

**Citation validity (deterministic, live).** The model writes markers such as `[S2]`. Each must map to a chunk that was retrieved for this request, passed the PostgreSQL recheck and was sent to the model. The server holds back text only while a marker is incomplete, drops any other marker, takes document and page from its own metadata, and flags an answer with no valid citation.

**Factual support (separate, offline).** A valid citation does not show that the chunk supports the sentence. Report two different numbers and never merge them:

| Measure | Question | Method |
| --- | --- | --- |
| Citation validity | Does the marker refer to a supplied chunk? | Code check on every answer |
| Faithfulness | Do the supplied chunks support the claims? | Ragas on the labelled set, plus a hand-checked sample |

The UI lets the reader open the cited page.

**If the LLM is unavailable,** return the retrieved passages with a clear notice.

## 6. Data management

| Store | Responsibility |
| --- | --- |
| PostgreSQL | Identities, workspaces, membership, documents and versions, chunk text and provenance, jobs, usage, traces. No conversation threads |
| Qdrant | Dense vectors, chunk text for BM25, `tenant_id`, document, version and chunk IDs |
| Object storage | Original files |

The schema is deliberately not designed here.

**Synchronization.** PostgreSQL and Qdrant cannot share a transaction. Three rules make this safe:

1. Point IDs are derived from version and chunk position, so retries overwrite rather than duplicate.
2. A version becomes searchable and active only after the Qdrant count matches.
3. Every search result is checked against PostgreSQL, so stale points are never shown.

**Deletion.** Mark deleted in PostgreSQL (invisible at once), then a job removes points, file and chunks. Keep a minimal audit record. Stale points can affect BM25 statistics until the job and Qdrant optimization finish **[V]**.

**Re-indexing.** For a new chunker or parser, build a new version and switch. For a new embedding model, build a new collection and switch a collection alias. Qdrant must always be rebuildable from PostgreSQL.

**Keyword search and fallback.** The primary is Qdrant BM25 on a full-text index with English stemming, stopwords and `scoring` enabled, with statistics scoped to the tenant's searchable points. The fallback is BM25 sparse vectors with the IDF modifier and the same corpus filter. Switching means building a new collection from PostgreSQL, and the sparse method needs `avg_len` set from the corpus. Switch if the full-text method is unavailable on the Cloud cluster or fails the acceptance checks.

**Version pinning.** Qdrant server **1.20.4** locally (never `latest`) and `qdrant-client` **1.20.1**. On Qdrant Cloud, select 1.20.x, record the reported version and re-run the checks before any upgrade.

**What was tested [T].**

| Check | Result |
| --- | --- |
| Full-text BM25 ranking, English stemming, finding `INV-2041` | Passed |
| Per-tenant IDF: 50 documents added to another tenant | Scoped score unchanged; unscoped score fell from 1.96 to 0.09 |
| Unsearchable points | Never returned, and excluded from scoped statistics |
| Tenant isolation: dense, BM25, sparse, fused, count, scroll | Passed |
| Sparse IDF scoping | Passed with synthetic sparse vectors, not the real BM25 encoder |

Not tested: Qdrant Cloud, Arm64, multiple shards, real data volume, or look-alike identifiers (the word tokenizer splits on hyphens).

## 7. Background processing

```mermaid
stateDiagram-v2
    [*] --> Queued: job committed with document
    Queued --> Running: claimed with SKIP LOCKED
    Running --> Running: heartbeat extends lease
    Running --> Succeeded: verified
    Running --> RetryWait: transient error
    Running --> Queued: lease expired, attempts remain
    Failed --> Queued: manual retry
    RetryWait --> Queued: backoff elapsed
    Running --> Failed: permanent error or attempts used up
    Succeeded --> [*]
    Failed --> [*]
```

All transitions happen asynchronously in the worker.

- **Creation:** in the same transaction as the change that needs it.
- **Execution:** concurrency of one. Parsing runs in a child process with memory and time limits, so a crash does not kill the worker.
- **Wake-up:** the API signals the worker over the private network. The worker drains the queue and goes quiet. A startup sweep and an hourly sweep catch lost signals. This lets Neon sleep.
- **Heartbeats:** every 30 s with a 120 s lease **[A]**.
- **Retries:** three attempts with increasing delay. An attempt is counted when claimed, so a document that crashes the worker cannot loop forever.
- **Idempotency:** one live job per version and type. Each claim has an attempt number, and only the current attempt may mark success, so a stalled worker cannot overwrite a newer run.

| Failure | Behaviour |
| --- | --- |
| Bad, encrypted or image-only PDF | FAILED at once with a user-readable reason |
| Parser timeout or memory limit | Retry with the light profile, then FAILED |
| Network, quota or store outage | Backoff and retry |
| Worker crash or VM restart | Lease expires; startup sweep requeues |
| Partial Qdrant upsert | Retry overwrites the same point IDs; nothing was searchable |
| Attempts used up | FAILED, partial data cleaned, previous version still served |

## 8. Security

| Control | Design |
| --- | --- |
| Authentication | Google OAuth, GitHub OAuth and restricted guest sessions. No passwords. OAuth uses state and PKCE where supported |
| Identity | Provider plus subject ID. Accounts are not linked automatically by email |
| Sessions | Server-side, `Secure`, `HttpOnly`, `SameSite=Lax` cookie, with CSRF protection |
| Tenant identity | Derived only from the server-side session. Client-supplied tenant values are ignored |
| Authorization | Workspace roles: owner, member, demo reader. Checked on every object access |
| Row-level security | Forced on every tenant-owned table. Session and identity lookup, which happens before a tenant is known, is handled separately |
| Database roles | The API role neither owns tables nor bypasses RLS. Tenant context is set per transaction. The worker has a separate role for claiming jobs |
| Qdrant | No row-level security, so filters are built in one place and every retrieval path is tested |
| Prompt injection | Documents are untrusted; no model tools; sanitized Markdown; remote images and links disabled |
| Upload safety | Size, page and signature checks; random object keys; non-root containers; resource limits |
| Files and secrets | Private bucket, API-authorized access, restricted environment files, CI secret store, secret scanning |

### Guest restrictions

Starting values **[A]**, set by configuration.

| Limit | Value |
| --- | --- |
| Workspace | Read-only sample corpus plus one private workspace |
| Uploads | 3 files, 10 MB and 30 pages each |
| Questions | 20 a day per session, also limited by IP |
| Session creation | Limited by IP |
| Expiry | Session, files, chunks, points and traces removed after 24 hours |
| Global cap | Daily ceiling on guest LLM calls and ingestion jobs |

Client IP is taken only from Caddy's forwarded header. In-process limits reset on restart and assume one API instance; daily quotas are stored in PostgreSQL.

### Required cross-tenant tests

Each uses two tenants with deliberately similar content and must fail closed.

| Path | Expectation |
| --- | --- |
| Dense, BM25 (primary and fallback), fused retrieval | No point from the other tenant |
| BM25 statistics | Scores unaffected by the other tenant's documents |
| Reranking, context and citations | Only the caller's chunks |
| Hydration and row-level security | Other tenant's IDs return nothing, even with the application filter removed |
| Document view, file download, delete, re-index | Denied without revealing that the object exists |
| Forged tenant value in a request | Ignored |
| Pooled connection reuse | No tenant context carries over |
| Guest against another guest, or writing to the sample corpus | Denied |

Residual risk: prompt injection can still distort an answer. It cannot reach other tenants or act, because the model has neither access nor tools.

## 9. Observability

| Signal | What is captured |
| --- | --- |
| Request tracing | One request ID through logs, traces and any job it creates |
| Retrieval | Latency per stage, returned IDs and scores |
| Generation | Time to first token, total time, model, errors |
| Usage | Input and output tokens, estimated cost |
| Jobs | Queue depth, age of oldest job, duration, retries, failures by class |
| Errors | Structured logs shipped to Grafana Cloud, with alerts on error rate and failed jobs |
| Quality online | Abstention rate, invalid citation rate, user feedback |
| Quality offline | Recall@K, Precision@K, MRR, nDCG@K, citation validity and Ragas faithfulness reported separately, context metrics |

Online signals are proxies. Recall can only be measured on labelled questions. Traces contain question text, so expire guest traces after 7 days **[A]**. Keep tenant and document IDs out of metric labels.

## 10. Deployment

```mermaid
flowchart TB
    U["Browser"] -->|"HTTPS, one origin"| C
    subgraph OCI["Oracle A1 VM: 2 OCPU, 12 GB, Arm64"]
        C["caddy"] --> API["api"]
        C --> SPA["React static files"]
        API -.->|wake| W["worker"]
        AL["alloy"]
    end
    API --> N[("Neon Postgres")]
    API --> QC[("Qdrant Cloud")]
    API --> OS[("OCI Object Storage")]
    API --> G["Gemini API"]
    W -.-> N
    W -.-> QC
    W -.-> OS
    API -.-> AL
    W -.-> AL
    AL -.-> GC["Grafana Cloud"]
    CI["GitHub Actions: test and build arm64"] -.->|images| OCI
```

**Home region.** Singapore is the intended OCI home region (`ap-singapore-1` **[A: identifier]**). Singapore West is a different region and is not an automatic substitute.

- The home region is selected when the tenancy is created and cannot be changed afterwards **[V]**.
- Always Free compute must be created in the home region **[V]**.
- A1 capacity is not guaranteed; "out of host capacity" errors happen **[V]**.
- If Singapore is unavailable at signup or provisioning, **stop**. Record it as a deployment risk and get the owner's approval before choosing another region. Oracle's FAQ suggests picking an adjacent region; this project does not do that without approval.
- Do not delete a tenancy to change region without checking the consequences. A forum report describes signup being blocked afterwards **[A]**.

Neither zero cost nor availability is guaranteed. Place Neon and Qdrant in Singapore as well, if offered.

**Same origin.** Caddy serves the React build and proxies the API under one hostname, so there is no CORS setup and no third-party cookie. Only ports 80 and 443 are public; SSH is restricted. A hostname is required for TLS and OAuth redirect addresses.

### Local development versus public showcase

| Concern | Laptop (16 GB) | Public showcase |
| --- | --- | --- |
| Processes | API, worker, web dev server | API, worker, Caddy, Alloy |
| Database and vectors | PostgreSQL and Qdrant containers, versions matched to cloud | Neon, Qdrant Cloud |
| Files | Local filesystem adapter | OCI Object Storage |
| LLM | Ollama (optional) or Gemini | Gemini |
| Monitoring | Optional Prometheus and Grafana profile | Grafana Cloud, no local Prometheus |
| Evaluation | Run here or in CI | Not run here |

Do not run parsing, evaluation and an Ollama model at the same time. Test against real Neon before release, because connection pooling and sleep behaviour differ from a local container.

### Memory budget on the VM **[A]**

| Item | Estimate |
| --- | --- |
| OS and Docker | 1 GB |
| API with embedder and reranker | 1 to 1.5 GB |
| Worker at parse peak | 3 to 6 GB |
| Caddy and Alloy | 0.3 GB |
| **Total at peak** | **5.3 to 8.8 GB of 12 GB** |

CPU is tighter than memory. Limit worker CPU and model threads so queries stay responsive.

### Free-tier limits

| Service | Limit | Consequence |
| --- | --- | --- |
| Oracle A1 | 2 OCPU, 12 GB; idle instances may be reclaimed **[V]** | Keep the VM disposable |
| OCI Object Storage | 20 GB and 50,000 requests a month on an Always Free account **[V]** | Cache served files on disk |
| Neon Free | 100 CU-hours and 1 GB per project; sleeps after 5 minutes **[V]** | No database polling |
| Qdrant Free | 0.5 vCPU, 1 GB RAM, 4 GB disk; suspended after 1 week unused, deleted after 4 **[V]** | Weekly real search from the VM |
| Gemini free | Per-project limits; content used to improve products **[V]** | Quotas and a visible warning |
| Grafana Cloud Free | 10K series, 14-day retention **[V]** | Low-cardinality metrics |

The running-cost target is ₹0 a month. It is a target, not a guarantee. Oracle normally asks for a card. A paid domain is optional, but some hostname is required. Any of these limits can change.

## 11. Technology selection

| Component | Selection | ADR | Status |
| --- | --- | --- | --- |
| Shape and API | Modular monolith, FastAPI, Pydantic | [0001](decisions/0001-modular-monolith.md) | Accepted |
| Parsing and chunking | Docling, HybridChunker plus rules | [0002](decisions/0002-parsing-docling.md) | Accepted |
| Embeddings | bge-small-en-v1.5 via FastEmbed | [0003](decisions/0003-embeddings-bge-small.md) | **Provisional** |
| Vector store | Qdrant 1.20.x | [0004](decisions/0004-qdrant-over-pgvector.md) | Accepted |
| Keyword search | Qdrant full-text BM25 | [0005](decisions/0005-bm25-full-text.md) | Accepted |
| Reranker | MiniLM cross-encoder | [0006](decisions/0006-reranker-minilm.md) | **Provisional** |
| Database and queue | Neon PostgreSQL | [0007](decisions/0007-postgres-job-queue.md) | Accepted |
| Generation and citations | Gemini and Ollama adapters | [0008](decisions/0008-llm-adapter-citations.md) | Accepted |
| Tenancy and auth | Server-derived tenant, RLS, OAuth, guests | [0009](decisions/0009-tenancy-and-auth.md) | Accepted |
| Hosting and frontend | Oracle A1, Caddy, React and TypeScript | [0010](decisions/0010-hosting-oracle.md) | Accepted |
| Observability and evaluation | Grafana Cloud, custom metrics, Ragas | [0011](decisions/0011-observability-evaluation.md) | Accepted |
| Fusion | RRF | [0012](decisions/0012-fusion-rrf.md) | **Provisional** |
| Version 1 scope | PDF only, single-turn, no cache | [0013](decisions/0013-v1-scope.md) | Accepted |
| Original files | OCI Object Storage | [0014](decisions/0014-oci-object-storage.md) | Accepted |

## 12. Risks, assumptions and experiments

| Risk | Mitigation |
| --- | --- |
| **Singapore unavailable at signup or provisioning** | Stop and request approval; no silent region change |
| No A1 capacity, instance reclaimed or terms changed | Scripted rebuild; any alternative host needs approval |
| Charges appear | Stay within Always Free, set budget alerts; alerts do not cap spend |
| Parsing exceeds memory or time on Arm | Caps, child process limits, light profile |
| Ingestion slows queries on 2 cores | Concurrency of one, CPU limits |
| Cross-tenant leak | Layered controls and the tests in section 8 |
| Qdrant Cloud or Arm behaves unlike the local test | Re-run checks; sparse-vector fallback |
| Gemini quota or model retirement | Configurable model, quotas, passages-only mode |
| Visitors upload sensitive files | Warning, 24-hour guest expiry, delete control |
| Reconciliation deletes wanted files | Separate buckets, age limit, deletion ceiling |
| Object Storage request quota (50,000 a month) | Disk cache for served files |
| Follow-up questions fail without history | State this in the interface |
| Demo goes down unnoticed | External check on a database-free liveness signal |

### Assumptions

- Memory, latency, size and guest limits are estimates.
- Docling, FastEmbed and the chosen models run acceptably on Arm64.
- Qdrant Cloud offers 1.20.x on the free tier in a suitable region.
- OCI Object Storage works through its S3-compatible interface behind the blob store.
- Traffic stays low enough for one API instance and one worker.

### Experiments for provisional decisions

Use 100 to 150 labelled questions, including unanswerable ones and exact identifiers, with evidence marked by document, page and text span. Split into tuning and held-out sets. Report bootstrap confidence intervals: on a set this small, a small gain may be noise. Run in the order below, because each depends on the one before.

| # | Decision | Compare | Metrics | Adopt a change only if |
| --- | --- | --- | --- | --- |
| E4 | Embeddings (0003) | bge-small, e5-small (with prefixes) | Recall@10, MRR, embed time, memory | E5 gains 0.03 or more in Recall@10 at acceptable cost |
| E6 | Fusion (0012) | RRF `k=2`, other `k`, weighted RRF, DBSF, weighted score sum | nDCG@10, Recall@10, also dense-only and BM25-only | Alternative beats RRF on held-out questions beyond noise |
| E5 | Reranking (0006) | None, MiniLM, bge-reranker-base; v2 M3 offline as ceiling | nDCG@5, p95 on 2 Arm cores, memory | Keep MiniLM if nDCG@5 gain is 0.05 or more and p95 under 1.5 s. Use a larger model only if it also meets latency |

### Other validation

| # | Check | Pass condition |
| --- | --- | --- |
| E1 | A1 instance in Singapore | Instance running |
| E2 | Docling on a 50-page PDF, 2 Arm cores | Under 5 minutes and 6 GB |
| E3 | Qdrant checks on Cloud and Arm64, plus look-alike identifiers | All pass |
| E7 | Chunking rules versus plain HybridChunker | Measurable gain |
| E8 | Abstention threshold | Acceptable false refusals |
| E9 | End-to-end latency from India | First token p95 under 5 s |

## 13. Sources

- [Oracle Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [Qdrant Cloud](https://qdrant.tech/cloud/), [full-text BM25](https://qdrant.tech/documentation/search/text-search/full-text-search/), [hybrid queries](https://qdrant.tech/documentation/search/hybrid-queries/), [1.19 release](https://qdrant.tech/blog/qdrant-1.19.x/index.md)
- [Oracle home region note](https://blogs.oracle.com/apex/?p=2710), [Oracle Free Tier FAQ](https://www.oracle.com/sg/cloud/free/faq/), [Qdrant releases](https://github.com/qdrant/qdrant/releases)
- [Neon plans](https://neon.com/docs/introduction/plans), [Neon regions](https://neon.com/docs/introduction/regions)
- [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)
- [Grafana pricing](https://grafana.com/pricing/)
- [Hugging Face Spaces](https://huggingface.co/docs/hub/en/spaces-overview)
