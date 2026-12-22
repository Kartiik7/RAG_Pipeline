# System Acceptance Criteria

**Document ID:** ACCEPT-001  
**Version:** 0.1  
**Status:** Draft — Under Development

## 1. Purpose

This document consolidates end-to-end acceptance scenarios for the V1 RAG Document Intelligence Platform. It does not replace the detailed acceptance criteria in individual requirement documents.

## 2. Core user journeys

### AC-001 — Registered user onboarding
**Priority:** Must

Given a visitor chooses email/password, Google, or GitHub registration, when registration succeeds, then the platform creates or resolves the correct user account and associates it with one personal tenant.

**Pass conditions**
- Duplicate identities are handled according to the authentication requirements.
- OAuth identities are not automatically linked based only on matching email.
- Email/password accounts activate immediately in V1 without mandatory email verification.
- The user receives access only to their own workspace.

### AC-002 — Guest onboarding and isolation
**Priority:** Must

Given a visitor starts guest access, when a guest workspace is created, then the guest can use that workspace without registration and cannot access another guest's data.

**Pass conditions**
- Guest session is validated server-side.
- Tenant scope is derived by the backend.
- Guest limits are enforced.
- Expired guest workspaces become inaccessible and enter cleanup.

### AC-003 — PDF upload and ingestion
**Priority:** Must

Given an authorized workspace owner uploads a supported text-based PDF, when the upload is accepted, then the system stores the original and processes it asynchronously until it is verified or failed.

**Pass conditions**
- Unsupported and oversized files are rejected.
- The upload response does not wait for full ingestion.
- Processing status is visible.
- Only verified completed documents are queryable.
- Worker interruption and retry do not create uncontrolled duplicates.

### AC-004 — Document selection
**Priority:** Must

Given a workspace contains multiple eligible documents, when the user selects all documents or a subset, then retrieval uses only the requested eligible documents.

**Pass conditions**
- Selected IDs are validated against the current tenant.
- Unselected documents are excluded in selected mode.
- Empty selection cannot be submitted.
- Frontend state does not replace backend authorization.

### AC-005 — Grounded question answering
**Priority:** Must

Given eligible documents contain evidence relevant to a question, when the user submits the question, then the system retrieves evidence and generates an answer grounded in that evidence.

**Pass conditions**
- Dense and lexical retrieval use tenant/document filters.
- Hybrid fusion is applied according to configured RRF settings.
- Reranking follows the approved evaluated configuration.
- Insufficient evidence results in a safe uncertainty/abstention response.
- Provider failure is not reported as a successful answer.

### AC-006 — Citation integrity
**Priority:** Must

Given an answer includes citations, when citations are displayed, then each citation resolves to a source supplied to the generation step and its metadata is derived from trusted records.

**Pass conditions**
- Unknown citation IDs are not displayed as valid sources.
- Page information is not fabricated.
- Citation validity and semantic faithfulness are evaluated separately.
- Source access remains tenant-scoped.

### AC-007 — Document deletion
**Priority:** Must

Given a workspace owner deletes a document, when deletion is accepted, then the document becomes unavailable for new retrieval and its associated data is cleaned up through a retryable process.

**Pass conditions**
- Cross-tenant deletion is denied.
- Vector points, object storage, metadata, and processing records are covered.
- Late worker results cannot restore the deleted document.
- The system does not claim deletion is complete while required cleanup remains pending.

### AC-008 — Administrative operations
**Priority:** Must

Given an authorized administrator inspects operational data or manages an abusive identity, then only permitted administrative actions are available and actions are auditable.

**Pass conditions**
- Non-admin access is denied.
- Private document content is not exposed by default.
- Failed-job diagnostics are appropriately redacted.
- Administrative actions record actor, target, time, and outcome.

## 3. Cross-cutting release gates

V1 must not be released until:
- Tenant isolation tests pass for API, database, Qdrant, object storage, and background jobs.
- Authentication and session security checks pass.
- Document deletion and partial-failure recovery are tested.
- Unsupported PDF behaviour is clear.
- Required usage limits have approved numeric values and are enforced.
- Backup and restore procedures are documented and tested.
- Critical retrieval and answer evaluation has a baseline.
- Production secrets are not present in source control or client bundles.
- Monitoring can identify API, worker, and dependency failures.

## 4. Values requiring approval

Performance targets, quotas, retention periods, rate-limit thresholds, backup objectives, and availability targets remain TBD and must be approved before production release.
