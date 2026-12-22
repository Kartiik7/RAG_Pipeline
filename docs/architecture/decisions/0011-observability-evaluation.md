# ADR 0011: Hosted metrics, per-query traces, custom plus Ragas evaluation

**Status:** Accepted (21 December 2026)

## Context
Little spare compute, and quality claims that must be demonstrable.

## Problem
Observe operations and measure retrieval honestly.

## Decision
Prometheus-format metrics and structured logs shipped by Grafana Alloy to Grafana Cloud. Per-query traces in PostgreSQL. Own retrieval metrics in CI; Ragas faithfulness offline on demand, reported separately from citation validity.

## Alternatives considered
Self-hosted Prometheus and Grafana in production; an LLM tracing platform; DeepEval; judging every live answer.

## Reasons for selection
Less load on the VM. Deterministic metrics cost nothing. Judge calls consume LLM quota.

## Trade-offs
14-day retention, one more external account, noisy LLM judges.

## Consequences
Version the evaluation set and results in the repository. Hand-check a sample of judge scores.
