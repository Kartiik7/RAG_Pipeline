# ADR 0007: PostgreSQL job queue over Celery and Redis

**Status:** Accepted (21 December 2026)

## Context
Low job volume, one worker, PostgreSQL already present.

## Problem
Durable background work without exhausting free quotas.

## Decision
A jobs table claimed with `FOR UPDATE SKIP LOCKED`, with leases, heartbeats, attempt numbers (counted at claim) and event-driven wake-up. The worker also runs expiry and orphan-cleanup jobs.

## Alternatives considered
Celery or RQ with Redis (self-hosted or Upstash); FastAPI background tasks; an off-the-shelf PostgreSQL queue library.

## Reasons for selection
The job is created in the same transaction as the document. No extra service. A constantly polling broker worker would exceed Upstash's free command quota, and constant database polling would exhaust Neon compute.

## Trade-offs
Retries, leases and recovery are our code and need tests. Self-hosted Redis with Celery would also work at zero cost. A library would reduce code, but its polling behaviour must suit Neon.

## Consequences
**Revisit if** there are multiple workers, high throughput, or a need for distributed rate limiting.
