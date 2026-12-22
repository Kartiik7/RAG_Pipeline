# Non-Functional Requirements — Performance and Scalability

**Document ID:** NFR-PERF-001  
**Version:** 0.1  
**Status:** Draft — Under Development

## 1. Purpose

This document defines performance and capacity expectations for the platform. Numeric service-level targets remain TBD until a representative workload and deployment capacity are measured.

## 2. Requirements

### PERF-001 — API responsiveness
**Priority:** Must

The system shall keep synchronous API operations responsive under the approved V1 workload.

**Acceptance criteria**
- Upload acknowledgement, document listing, status checks, and authentication do not wait for full document ingestion.
- Latency is measured at defined percentiles under a documented workload.
- Targets for p50, p95, and p99 are approved before release.

### PERF-002 — Asynchronous ingestion
**Priority:** Must

The system shall process accepted documents asynchronously.

**Acceptance criteria**
- Upload acknowledgement is separated from parsing, embedding, and indexing completion.
- Job status is available to the client.
- Worker throughput and queue delay are measurable.
- A target for ingestion completion time is approved using representative PDFs.

### PERF-003 — Query latency
**Priority:** Must

The system shall measure end-to-end query latency and major pipeline stages.

**Acceptance criteria**
- Retrieval, reranking, context construction, and generation timings are distinguishable.
- Streaming time-to-first-token is measured if streaming is enabled.
- Performance targets are defined separately for local and hosted inference where applicable.
- Slow-provider behaviour does not block unrelated API operations indefinitely.

### PERF-004 — Resource-bounded processing
**Priority:** Must

The system shall constrain CPU, memory, file, and model-processing resource consumption.

**Acceptance criteria**
- File and page limits are enforced.
- Worker concurrency is configurable.
- Large or pathological documents cannot consume unbounded resources.
- Processing timeouts and cancellation behaviour are defined.

### PERF-005 — Horizontal growth readiness
**Priority:** Should

The architecture should allow API and worker processes to scale independently when deployment capacity permits.

**Acceptance criteria**
- API and worker responsibilities are separable.
- Job coordination prevents duplicate finalization when multiple workers run.
- Shared state is stored in appropriate persistent services rather than process memory alone.
- Scaling limitations of the selected database and free-tier infrastructure are documented.

## 3. Workload definition required

Before setting numerical targets, define:
- Expected concurrent users and queries
- Typical and maximum PDF size/page count
- Average chunks per document
- Ingestion jobs per hour
- Query mix and retrieval candidate count
- Local versus hosted model usage
- Deployment CPU, memory, storage, and network limits

## 4. Open decisions

All latency, throughput, concurrency, and capacity targets are TBD. Establish targets through baseline measurements on the intended deployment class rather than selecting arbitrary numbers.
