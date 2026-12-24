# ADR 0005: Qdrant full-text BM25 with per-tenant statistics

**Status:** Accepted (21 December 2026); Cloud and Arm64 verification outstanding (E3)

## Context
Exact terms matter, and many tenants share one collection.

## Problem
Provide BM25 whose ranking is not influenced by other tenants.

## Decision
BM25 on a full-text index with scoring, English stemming and stopwords. Statistics are computed over the tenant's searchable points. Fallback: BM25 sparse vectors with the IDF modifier and the same corpus filter. Qdrant 1.20.4 and client 1.20.1.

## Alternatives considered
Sparse vectors as primary; OpenSearch; ParadeDB; PostgreSQL full-text search.

## Reasons for selection
No `avg_len` to maintain, and tenant-scoped statistics. A local test passed ranking, stemming, isolation and statistics scoping. Unscoped statistics changed one score from 1.96 to 0.09 after another tenant added documents.

## Trade-offs
A newer method, and chunk text is stored in Qdrant. The word tokenizer splits hyphenated identifiers.

## Consequences
Every prefetch carries the tenant and searchable filter. Switching to the fallback means building a new collection from PostgreSQL. The fallback was tested only for scoping, with synthetic vectors.
