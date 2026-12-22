# ADR 0012: Reciprocal Rank Fusion

**Status:** Provisional, pending experiment E6

## Context
Dense similarity and BM25 scores are on unrelated scales.

## Problem
Combine them without a large labelled set.

## Decision
Provisionally use RRF at Qdrant's defaults (`k=2`, equal weights).

## Alternatives considered
Other values of `k`; weighted RRF; distribution-based score fusion; weighted sum of normalized scores.

## Reasons for selection
Rank-based, so no score calibration is needed.

## Trade-offs
Ignores score gaps. Fused scores are not relevance probabilities and must not drive abstention.

## Consequences
E6 compares the options on held-out questions, with dense-only and BM25-only baselines. Change only for a gain beyond noise.
