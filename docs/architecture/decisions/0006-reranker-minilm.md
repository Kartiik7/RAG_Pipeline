# ADR 0006: MiniLM cross-encoder, not a larger reranker

**Status:** Provisional, pending experiment E5

## Context
Two CPU cores serve interactive queries.

## Problem
Improve ordering within a latency budget.

## Decision
Provisionally, `cross-encoder/ms-marco-MiniLM-L-6-v2` in ONNX on the top 20 candidates. Quantize only if latency needs it. Switchable by configuration.

## Alternatives considered
BGE Reranker v2 M3; bge-reranker-base; Cohere Rerank; Qdrant-hosted ColBERT; no reranker.

## Reasons for selection
It is the smallest practical option. A third-party CPU test reported about 20 s for v2 M3 and 5 s for bge-base on 30 candidates; this is not verified on our hardware. Cohere trial limits are unsuitable for a public demo.

## Trade-offs
Trained on web search data, English only, weaker than large models. Its scores need calibration before use as an abstention threshold.

## Consequences
E5 compares no reranking, MiniLM, bge-reranker-base, and v2 M3 offline. Keep MiniLM for an nDCG@5 gain of 0.05 or more with p95 under 1.5 s; otherwise remove it or adopt a larger model that meets latency. v2 M3 may be run offline as a quality ceiling.
