# Evaluation Requirements — Retrieval Quality

**Document ID:** EVAL-RETR-001  
**Version:** 0.1  
**Status:** Draft — Under Development

## 1. Purpose

This document defines how retrieval quality will be measured and compared. The goal is to establish evidence that the retrieval pipeline returns relevant, tenant-correct source chunks.

## 2. Evaluation dataset

### EVAL-RETR-001 — Maintain a retrieval evaluation dataset
**Priority:** Must

The project shall maintain a versioned evaluation dataset containing representative questions and expected supporting document passages.

**Acceptance criteria**
- Dataset examples include single-document and multi-document questions.
- Examples cover direct lookup, semantic paraphrase, keyword-heavy, and multi-hop or synthesis-style questions where supported.
- Each example identifies relevant source documents and supporting page/chunk locations where possible.
- Dataset content is permitted for evaluation and does not contain unintended private data.
- Dataset changes are versioned.

### EVAL-RETR-002 — Measure retrieval relevance
**Priority:** Must

The project shall evaluate retrieval quality using appropriate ranking metrics.

**Acceptance criteria**
- At least Recall@K and MRR or nDCG@K are calculated.
- K values and relevance-label methodology are documented.
- Metrics are calculated on a fixed evaluation split.
- Results can be compared across retrieval configurations.

### EVAL-RETR-003 — Compare retrieval strategies
**Priority:** Must

The project shall compare dense, lexical, and hybrid retrieval configurations.

**Acceptance criteria**
- Dense-only and lexical-only baselines are measured.
- Hybrid retrieval with RRF is measured.
- Candidate counts and fusion configuration are recorded.
- Comparisons use the same dataset and evaluation procedure.

### EVAL-RETR-004 — Evaluate reranking
**Priority:** Should

The project should measure the impact of cross-encoder reranking.

**Acceptance criteria**
- Reranking is compared against the same candidate set without reranking.
- At least one suitable lightweight reranker is benchmarked.
- Quality, latency, and resource cost are considered together.
- The selected reranker is not finalized solely from intuition.

### EVAL-RETR-005 — Evaluate tenant and document filtering
**Priority:** Must

The project shall verify that retrieval filters correctly enforce tenant and selected-document scope.

**Acceptance criteria**
- Test data includes multiple tenants and documents.
- Queries cannot retrieve chunks from another tenant.
- Selected-document queries exclude unselected documents.
- All-document queries include only eligible documents in the current tenant.
- Empty selected scope returns no retrieval results and is rejected at the API boundary.

### EVAL-RETR-006 — Record retrieval experiment configuration
**Priority:** Must

The project shall record configuration for each retrieval evaluation run.

**Acceptance criteria**
- Embedding model/version, index configuration, candidate counts, fusion settings, reranker, and dataset version are recorded.
- Results are reproducible to the extent permitted by model and infrastructure behaviour.
- Regressions can be compared against a prior baseline.

## 3. Suggested metrics

- Recall@K
- MRR
- nDCG@K
- Precision@K where labels support it
- Retrieval latency
- Candidate-set size
- Reranker latency
- Tenant-filter violation count (target: zero)

## 4. Open decisions

- Dataset size and labeling process
- Exact K values
- Relevance grading scale
- Acceptance thresholds
- Whether Ragas is used for any retrieval-related metric or custom scripts are preferred
