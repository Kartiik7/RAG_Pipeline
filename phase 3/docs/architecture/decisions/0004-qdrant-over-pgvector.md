# ADR 0004: Qdrant over pgvector

**Status:** Accepted (21 December 2026)

## Context
Retrieval needs dense search, real BM25 and strict tenant filtering.

## Problem
Whether to add a second datastore.

## Decision
Qdrant 1.20.x (1.20.4 locally, client 1.20.1), self-hosted locally and Qdrant Cloud free tier publicly. One shared collection with a tenant index. PostgreSQL stays the source of truth.

## Alternatives considered
pgvector with PostgreSQL full-text search; ParadeDB; Pinecone; OpenSearch.

## Reasons for selection
Dense search, BM25, fusion and filtering in one query. It also keeps vector load off Neon's compute and storage quota.

## Trade-offs
Dual writes, a second free tier that suspends when unused, and more to operate. pgvector would give one transactional store with row-level security, but its built-in full-text ranking is not BM25.

## Consequences
Synchronization rules, a rebuild path and tenant-isolation tests on every retrieval operation are mandatory. **Revisit if** hybrid search does not beat dense-only search on the labelled set: pgvector would then be the simpler choice.
