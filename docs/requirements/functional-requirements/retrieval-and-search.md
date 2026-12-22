# Functional Requirements — Retrieval and Search

**Document ID:** FR-RETR-001  
**Version:** 0.1  
**Status:** Draft — Under Development  
**Parent:** `../system-requirements.md`

## 1. Purpose and scope

This document specifies how the platform retrieves relevant document chunks for a user query. Retrieval must respect tenant isolation and the selected document scope.

V1 direction: dense and sparse/full-text retrieval in Qdrant, followed by Reciprocal Rank Fusion (RRF), with cross-encoder reranking subject to evaluation. Each question is independent; conversational query rewriting is not included in V1.

## 2. Functional requirements

### RETR-001 — Accept query
**Priority:** Must

The system shall accept a natural-language question from an authorized workspace.

**Acceptance criteria**
- The query is validated for presence and configured length limits.
- The backend derives the tenant from the server-side user or guest context.
- The request identifies either all eligible documents or a selected document subset.
- Invalid or empty selected-document scope is rejected.

### RETR-002 — Enforce retrieval scope
**Priority:** Must

The system shall restrict retrieval to eligible documents in the current tenant and requested document scope.

**Acceptance criteria**
- Tenant filtering is applied by the backend to every retrieval path.
- Selected document IDs are checked for ownership.
- Unprocessed, failed, deleting, and deleted documents are excluded.
- Client-provided tenant IDs cannot broaden retrieval scope.
- Cross-tenant retrieval tests demonstrate isolation.

### RETR-003 — Dense retrieval
**Priority:** Must

The system shall retrieve semantically relevant chunks using dense vector similarity.

**Acceptance criteria**
- Query embeddings use a compatible configured embedding model.
- Dense search is filtered by tenant and document scope.
- The number of candidates is configurable.
- Model and index compatibility are checked.

### RETR-004 — Lexical retrieval
**Priority:** Must

The system shall retrieve keyword-relevant chunks using the configured Qdrant full-text/BM25 capability.

**Acceptance criteria**
- Lexical retrieval uses the same tenant and document filters as dense retrieval.
- Tokenization and text-field configuration are documented.
- Sparse-vector BM25 may be used as a fallback if the selected Qdrant full-text configuration cannot meet requirements.
- The exact fallback decision is recorded in technical design.

### RETR-005 — Hybrid result fusion
**Priority:** Must

The system shall combine dense and lexical retrieval results using Reciprocal Rank Fusion.

**Acceptance criteria**
- Results from both retrieval methods are combined.
- Duplicate chunk results are consolidated.
- RRF configuration is recorded and configurable.
- Missing results from one retrieval path do not cause the entire query to fail if the other path can provide valid candidates.
- The system records enough retrieval metadata for evaluation and debugging.

### RETR-006 — Rerank candidates
**Priority:** Should

The system should rerank fused retrieval candidates using a cross-encoder before context construction.

**Acceptance criteria**
- Reranking operates only on candidates already filtered by tenant and document scope.
- The reranker returns a ranked subset with scores or ordering metadata.
- Reranking failure follows a documented fallback policy.
- MiniLM Cross-Encoder is provisional and must be benchmarked against no reranker and suitable alternatives before final selection.

### RETR-007 — Construct retrieval context
**Priority:** Must

The system shall construct a bounded context from the highest-ranked eligible chunks.

**Acceptance criteria**
- Context includes chunk text and source provenance.
- Context size respects the configured model/context budget.
- Chunks are not silently attributed to a different document.
- Duplicate or highly redundant chunks may be reduced according to a documented policy.
- The final context can be traced to the retrieval results.

### RETR-008 — Handle no relevant results
**Priority:** Must

The system shall handle queries for which retrieval produces no sufficiently relevant evidence.

**Acceptance criteria**
- The system does not fabricate source evidence.
- The response communicates that the available documents do not provide sufficient information.
- The threshold or decision policy is configurable and evaluated.
- No unsupported citations are generated.

### RETR-009 — Independent queries in V1
**Priority:** Must

The system shall process each question independently in V1.

**Acceptance criteria**
- Previous questions are not automatically rewritten into the current query.
- Conversation history is not required for retrieval correctness.
- The current request's document scope is applied independently.
- Any future conversational retrieval feature requires a separate requirement and design decision.

## 3. Retrieval observability

The system should capture retrieval stage timings, candidate counts, selected document scope, model/index versions, and evaluation-safe identifiers. Sensitive document text should not be placed in ordinary logs.

## 4. Open decisions

- Dense and lexical candidate counts
- RRF constant and tuning approach
- Reranker model and candidate limit
- Similarity/relevance thresholds
- Context budget and chunk diversity policy
- Qdrant full-text configuration versus sparse-vector fallback
- Query length and timeout limits
