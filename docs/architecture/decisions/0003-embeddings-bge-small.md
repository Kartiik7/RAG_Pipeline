# ADR 0003: bge-small-en-v1.5 over E5 and larger BGE models

**Status:** Provisional, pending experiment E4

## Context
Embeddings run on CPU, at ingestion and on every query.

## Problem
Balance retrieval quality against latency and memory.

## Decision
Provisionally, `BAAI/bge-small-en-v1.5` (384 dimensions, 512-token limit) through FastEmbed (ONNX).

## Alternatives considered
| Model | Note |
| --- | --- |
| intfloat/multilingual-e5-small | Same size class, multilingual, needs `query:` and `passage:` prefixes |
| bge-base-en-v1.5 | Larger (768 dimensions), more compute and storage |
| bge-m3 | Multilingual and strong, too heavy for this VM |
| Hosted embeddings | Quotas, network dependency, data leaves the system |

## Reasons for selection
Small, English-focused to match version 1 scope, and available in ONNX. Model properties come from model cards and were not re-checked for this ADR.

## Trade-offs
No Hindi or other non-English support. A lower quality ceiling than larger models.

## Consequences
E4 compares it with e5-small on the labelled set; adopt e5-small only for a gain of 0.03 or more in Recall@10 at acceptable cost. Check how the library applies the BGE query instruction. Changing the model means a new collection and an alias switch.
