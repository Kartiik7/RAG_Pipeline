# Non-Functional Requirements — Reliability and Availability

**Document ID:** NFR-REL-001  
**Version:** 0.1  
**Status:** Draft — Under Development

## 1. Purpose

This document defines reliability, recovery, consistency, and availability expectations for the V1 platform.

## 2. Requirements

### REL-001 — Graceful dependency failure
**Priority:** Must

The system shall handle temporary unavailability of dependent services without reporting false success.

**Acceptance criteria**
- Failures in PostgreSQL, Qdrant, OCI Object Storage, or inference providers are detected.
- Affected operations return a safe failure or retryable status.
- The system does not mark an upload, ingestion job, or answer complete when required stages have failed.
- Dependency timeouts are configured.

### REL-002 — Durable ingestion job state
**Priority:** Must

The system shall persist ingestion job state so that work can recover after process interruption.

**Acceptance criteria**
- Job state survives API/worker restarts.
- Stale jobs can be detected.
- Job claiming and completion are coordinated to avoid unsafe concurrent processing.
- Recovery behaviour is tested.

### REL-003 — Idempotent processing
**Priority:** Must

The system shall make retryable ingestion and deletion operations idempotent.

**Acceptance criteria**
- Retrying a stage does not create uncontrolled duplicate chunks or vector points.
- Repeated deletion requests converge on a deleted state.
- Late worker results cannot make a deleted document queryable.
- Idempotency behaviour is covered by automated tests.

### REL-004 — Data consistency across stores
**Priority:** Must

The system shall manage consistency between PostgreSQL, Qdrant, and object storage.

**Acceptance criteria**
- PostgreSQL is the source of truth for application ownership and document metadata.
- Qdrant indexes can be rebuilt from authoritative processing data where retained.
- Partial cross-store operations are recorded and recoverable.
- The system does not assume a distributed transaction across all stores.

### REL-005 — Backup and restore
**Priority:** Must

The production deployment shall have a documented backup and restore procedure for critical application data.

**Acceptance criteria**
- PostgreSQL backup and restore are documented and tested.
- Original document backup/retention behaviour is documented.
- Qdrant recovery or rebuild procedures are documented.
- Recovery point and recovery time objectives are proposed and approved before production reliance.

### REL-006 — Deletion completion integrity
**Priority:** Must

The system shall distinguish deletion requested, deletion in progress, and deletion completed.

**Acceptance criteria**
- User-facing status does not claim full deletion while required cleanup remains incomplete.
- Cleanup retries are possible.
- Failures are observable to authorized operators.
- Retention and backup copies are covered by the approved deletion policy.

### REL-007 — Availability measurement
**Priority:** Should

The system should measure service availability and dependency health.

**Acceptance criteria**
- Health checks cover critical components.
- Availability measurement excludes or separately identifies planned maintenance and external provider outages according to a documented policy.
- An availability target is approved only after deployment constraints are understood.

## 3. Open decisions

- RPO and RTO
- Backup frequency and retention
- Availability target
- Maintenance policy
- Recovery strategy for Qdrant and object storage
- Behaviour during extended hosted-LLM provider outage
