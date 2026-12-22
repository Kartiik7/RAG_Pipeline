# ADR 0013: Version 1 scope

**Status:** Accepted (21 December 2026)

## Context
One developer, 2 CPU cores, free-tier quotas.

## Problem
Keep the first version small and citations accurate.

## Decision
English text-based PDFs only; no OCR or DOCX. Each question is independent: no conversation history or query rewriting. No answer caching.

## Alternatives considered
OCR; DOCX support; multi-turn chat with rewriting; an answer cache.

## Reasons for selection
OCR is slow on CPU. DOCX has no fixed page numbers. Rewriting adds an LLM call. A cache adds invalidation and tenant-safety risk.

## Trade-offs
Scanned files are rejected, follow-up questions lack context, and repeated questions consume quota.

## Consequences
The interface must state these limits.
