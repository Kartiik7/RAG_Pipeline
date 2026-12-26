# ADR 0018: Job queue and worker design

**Status:** Accepted  
**Date:** 2026-12-26

## Context

The platform needs durable background work without polling PostgreSQL while idle. The API and worker use separate processes and restricted database roles. Phase 5 has no production job handlers; later phases will add them.

## Decision

- Store jobs in a tenant-owned PostgreSQL `jobs` table. Create a job in the same tenant transaction as the change that requires it.
- Claim one job at a time per worker with `FOR UPDATE SKIP LOCKED`. Count an attempt when claimed. Use a lease, periodic heartbeat, and fencing by job ID, attempt number, and lease owner for all updates made after execution.
- Retry transient errors at increasing delays with jitter, for at most three claims by default. Store only a fixed error class and code, never exception text.
- Keep payloads small and identifier-only. Enforce one live job per type and deduplication key.
- The API sends a best-effort TCP wake signal after the enqueue transaction commits. The worker drains the queue, then waits on a signal, the next scheduled job time, or an hourly recovery sweep. It performs no database queries while idle.
- Give `rag_worker` cross-tenant access only to `jobs`, and only for claiming and scheduling columns. All workspace maintenance remains tenant- or user-context scoped.
- Run expired identity cleanup as scheduled maintenance in the worker. Test handlers exist only in test code; the shipped registry has no job handlers in this phase.
- On shutdown, stop claiming, cancel the active handler, release its lease and refund that attempt. On Windows, use `SelectorEventLoop` and handle termination without `loop.add_signal_handler`.

## Alternatives considered

Celery, Redis-backed queues, polling, and adding a separate broker or queue service.

## Reasons for selection

The existing PostgreSQL database provides durable transactions and row locking. Transactional enqueueing preserves consistency with the change that requires work. Event-driven wake-up avoids keeping Neon compute active while the queue is empty.

## Trade-offs

Lease recovery, fencing, retries, wake signals, and shutdown are application responsibilities. TCP signals can be lost, so startup and hourly sweeps recover queued work. A worker process executes only one job at a time.

## Consequences

Every worker update must be fenced. Queue tests must prove concurrency safety, tenant isolation, idle silence, and recovery. Later phases add job types only after defining their payload, tenant access, timeout, retry behavior, and idempotency.
