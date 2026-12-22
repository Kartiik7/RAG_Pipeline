# Functional Requirements — Usage and Limits

**Document ID:** FR-LIMIT-001  
**Version:** 0.1  
**Status:** Draft — Under Development  
**Parent:** `../system-requirements.md`

## 1. Purpose and scope

This document defines how the platform applies resource and usage limits to guest and registered workspaces. Exact numeric limits are intentionally TBD until capacity, cost, and product testing provide evidence.

## 2. Functional requirements

### LIMIT-001 — Configure workspace limits
**Priority:** Must

The system shall support configurable limits for workspace usage.

**Acceptance criteria**
- Limits can cover document count, file size, storage, query volume, and other resource-consuming operations.
- Limits are enforced by backend services.
- Limit values are not controlled solely by the frontend.
- Different policies may be configured for guest and registered workspaces.

### LIMIT-002 — Enforce upload limits
**Priority:** Must

The system shall enforce configured upload limits before accepting document processing work.

**Acceptance criteria**
- Per-file and per-workspace limits are checked.
- A rejected upload does not create an accessible partially accepted document.
- The user receives a clear reason that does not expose internal configuration unnecessarily.
- Concurrent uploads cannot bypass aggregate workspace limits.

### LIMIT-003 — Enforce query limits
**Priority:** Must

The system shall enforce configured query and generation limits.

**Acceptance criteria**
- Query limits are checked server-side.
- Concurrent requests cannot bypass the configured allowance.
- A limit-reached response is returned consistently.
- Failed requests are handled according to a documented counting policy.

### LIMIT-004 — Display usage
**Priority:** Should

The system should display relevant workspace usage information.

**Acceptance criteria**
- Users can see applicable usage measures where available.
- Displayed values are derived from backend records.
- The UI distinguishes current usage from remaining allowance.
- Internal resource details are not exposed.

### LIMIT-005 — Apply guest restrictions
**Priority:** Must

The system shall apply stricter configurable resource limits to guest workspaces than to registered workspaces where the approved policy requires it.

**Acceptance criteria**
- Guest limits are associated with the guest workspace.
- Guest limits cannot be bypassed by changing client-supplied tenant identifiers.
- Guest limits are enforced across concurrent requests.

### LIMIT-006 — Handle limit changes
**Priority:** Should

The system should apply updated limit policies consistently.

**Acceptance criteria**
- Policy changes take effect according to a defined activation rule.
- Existing usage is not silently erased when a policy changes.
- The system defines how a workspace already above a newly reduced limit is treated.
- Policy changes are auditable when performed administratively.

## 3. Open decisions — required before public release

| Limit | Guest | Registered |
|---|---:|---:|
| Maximum PDF file size | TBD | TBD |
| Maximum documents per workspace | TBD | TBD |
| Maximum pages per PDF | TBD | TBD |
| Maximum stored data | TBD | TBD |
| Queries per time window | TBD | TBD |
| Concurrent ingestion jobs | TBD | TBD |
| Query input length | TBD | TBD |

No numeric value should be invented in implementation without approval.
