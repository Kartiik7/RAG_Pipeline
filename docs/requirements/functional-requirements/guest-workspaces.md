# Functional Requirements — Guest Workspaces

**Document ID:** FR-GUEST-001  
**Version:** 0.1  
**Status:** Draft — Under Development  
**Parent:** `../system-requirements.md`

## 1. Purpose and scope

This document specifies temporary, unauthenticated guest access. A guest can try the platform without creating a registered account. Guest data must be isolated from registered-user data and from other guest sessions.

Guest access is not an authentication method for a registered account. The server creates and manages a temporary guest identity and workspace.

## 2. Agreed product direction

- Guests can use the platform without registering.
- Each guest session receives an isolated temporary tenant/workspace.
- A guest can upload multiple supported PDFs, subject to configurable limits.
- A guest can query their eligible documents and view citations.
- A guest can delete their own documents.
- Guest workspaces expire after a configurable retention period.
- Exact retention, upload, storage, and query limits remain TBD.
- Guest data must never be visible to another guest or registered user.

## 3. Functional requirements

### GUEST-001 — Create guest workspace
**Priority:** Must

The system shall create an isolated temporary guest workspace when a visitor starts guest access.

**Acceptance criteria**
- A guest workspace is created without requiring registration.
- The workspace is assigned a server-generated tenant identifier.
- The guest receives a browser-held session credential that does not expose the tenant identifier as proof of authorization.
- Repeated requests using a valid guest session resolve to the same active workspace.
- A new independent guest session cannot access an existing guest workspace.

### GUEST-002 — Guest session continuity
**Priority:** Must

The system shall allow a guest to continue using their active workspace across requests from the same valid browser session.

**Acceptance criteria**
- The backend validates the guest session on each protected guest request.
- Missing, invalid, or expired guest credentials are rejected.
- The client cannot select an arbitrary guest tenant by submitting a tenant ID.
- Session rotation or renewal behaviour is defined during technical design.

### GUEST-003 — Guest document upload
**Priority:** Must

The system shall allow a guest to upload multiple V1-supported PDF documents within configured guest limits.

**Acceptance criteria**
- Uploads are associated with the current guest tenant on the server.
- Unsupported file types and files exceeding configured limits are rejected.
- Guest uploads follow the same validation and ingestion pipeline as registered-user uploads.
- A guest cannot upload into another tenant by manipulating request data.

### GUEST-004 — Guest document management
**Priority:** Must

The system shall allow a guest to view and delete documents belonging to the guest workspace.

**Acceptance criteria**
- The guest can list only documents in the current guest tenant.
- The guest can request deletion only for documents owned by that tenant.
- Requests for another tenant's document do not disclose its existence or contents.
- Deletion follows the document-deletion lifecycle defined in `document-management.md`.

### GUEST-005 — Guest querying
**Priority:** Must

The system shall allow a guest to query documents that are successfully processed and eligible for retrieval in the guest workspace.

**Acceptance criteria**
- Retrieval is constrained to the current guest tenant.
- Unprocessed, failed, deleted, or otherwise ineligible documents are excluded.
- The guest can query all eligible documents or a selected subset.
- Selected document IDs are validated against the current guest tenant.
- An empty selected-document scope cannot be submitted as a valid query.

### GUEST-006 — Guest usage restrictions
**Priority:** Must

The system shall apply configurable usage limits to guest workspaces.

**Acceptance criteria**
- Configured document-count, file-size, storage, and query limits are enforced server-side.
- Limit values are centrally configurable rather than hard-coded in frontend code.
- The system returns a clear limit-reached response.
- Exact V1 values are recorded in the approved usage policy before release.

### GUEST-007 — Guest workspace expiration
**Priority:** Must

The system shall expire guest workspaces according to a configurable retention policy.

**Acceptance criteria**
- An expired guest workspace cannot be used for further upload, listing, or querying.
- Expired workspace data is queued for cleanup.
- Cleanup covers application metadata, vector records, stored source files, and related processing records.
- Cleanup is retryable when one or more storage systems are temporarily unavailable.
- The retention duration and cleanup grace period remain TBD pending approval.

### GUEST-008 — Guest-to-account conversion
**Priority:** Could

The system may support converting or transferring a guest workspace to a newly registered account in a future release.

**Acceptance criteria**
- This feature is not required for V1.
- Guest data must not be automatically attached to an account based only on matching email addresses.
- Any future transfer must verify ownership of both the guest session and destination account and must preserve tenant isolation.

## 4. Failure and abuse scenarios

- Expired guest session: reject the request and explain that the guest workspace is no longer available.
- Guest quota exceeded: reject the operation without partially creating an accessible document.
- Cleanup failure: retain a retryable cleanup state and avoid treating the data as fully deleted.
- Forged tenant or document identifier: deny access without revealing cross-tenant resource details.
- Excessive guest creation or querying: apply configured abuse controls.

## 5. Dependencies

- Authentication and user management
- Document management and ingestion
- Tenant isolation and authorization
- Usage limits
- Data retention and deletion
- Background job processing

## 6. Open decisions

- Guest session lifetime and renewal policy
- Guest workspace retention duration
- Maximum guest documents, file size, storage, and query volume
- Whether guests may use streaming responses
- Whether guest workspaces can ever be converted to registered accounts
