# Product Scope and User Roles

| Attribute | Details |
|---|---|
| Document | Product Scope and User Roles |
| Project | Document Intelligence Platform |
| Version | 0.1 |
| Status | Draft |
| Last updated | 2026-12-21 |
| Source baseline | System Requirements Specification v0.1 supplied for this task |

## 1. Purpose

This document defines the proposed Version 1 product boundary, intended user groups, system roles, and high-level workspace ownership model for the Document Intelligence Platform. It establishes a shared scope baseline for the detailed functional and non-functional requirements; it does not replace those specifications.

The source baseline is a draft and no approval was provided. Requirements in this document therefore remain draft requirements pending review and approval.

## 2. Scope

### 2.1 Product scope

The Document Intelligence Platform is a web application for asking natural-language questions about English, text-based PDF documents. It uses retrieval-augmented generation (RAG) to find relevant document content and generate answers with document and page-level source citations.

Version 1 is intended to support individual guest and registered-user workspaces, document ingestion and management, single- and multi-document querying, selectable retrieval scope, operational administration, and evaluation of retrieval and answer quality.

### 2.2 Intended audiences

The following are intended audiences and use cases, not separate system roles:

- **Business professionals:** explore company documentation, reports, policies, manuals, and internal knowledge resources.
- **Students and researchers:** explore academic papers, research documents, study materials, and technical publications.
- **Technical teams:** explore software documentation, engineering specifications, and technical manuals.

### 2.3 Version 1 capability boundary

The following capability areas are included in the draft Version 1 scope. Detailed behavior and limits belong in the companion specifications identified in [Section 8](#8-related-documents-and-dependencies).

| Capability area | Draft Version 1 boundary |
|---|---|
| Authentication | Google OAuth and GitHub OAuth for registered users; email/password authentication is a proposed addition pending explicit scope approval |
| Guest access | Restricted, unauthenticated access using an isolated temporary workspace |
| Workspaces | Persistent personal workspaces for registered users; temporary workspaces for guests |
| Documents | Upload, validation, management, status tracking, and deletion of supported PDFs |
| Ingestion | Structured extraction, document-aware chunking, embedding generation, and asynchronous indexing |
| Retrieval | Dense and sparse retrieval, hybrid retrieval, multi-document queries, and all-documents or selected-documents scope |
| Reranking | Cross-encoder reranking is conditional on benchmark approval; it is not an unconditional release commitment |
| Answers and sources | LLM-generated answers grounded in retrieved content, with document and page references |
| Limits and operations | Configurable usage limits, rate limiting, application monitoring, and operational handling of failed jobs |
| Evaluation | Retrieval and answer-quality evaluation |

The detailed specifications must refine each boundary without weakening the ownership, role, or release-scope decisions stated here.

### 2.4 Version 1 exclusions

The following are outside the draft Version 1 scope:

- OCR and scanned-PDF processing.
- DOCX and PPTX support.
- Image-only documents and multilingual document processing.
- Voice interaction, conversational memory, and follow-up query rewriting.
- Collaborative workspaces, team invitations, and organization-level administration.
- Enterprise SSO, foundation-model fine-tuning, and native mobile applications.
- Advanced workflow automation.
- A publicly accessible administrative dashboard.

These exclusions do not prevent future consideration, but adding them to Version 1 requires an explicit scope change. The supported document and file-validation behavior is to be specified in the document-management and ingestion specifications.

## 3. Draft Requirements

All requirements below are derived from the supplied System Requirements Specification v0.1. Their status is **Draft**, not Approved.

### FR-SCOPE-001 — Provide document-grounded question answering

- **Requirement:** The system shall allow an eligible user to ask natural-language questions about eligible English, text-based PDF documents in that user's workspace and shall present answers with document and page-level source references.
- **Priority:** Must
- **Rationale:** This is the core product capability and distinguishes the platform from a general-purpose chatbot or a basic file store.
- **Preconditions:** The user has access to a workspace containing at least one successfully processed, eligible document.
- **Expected behaviour:** The system uses retrieved content from the user's permitted retrieval scope to generate a response and identifies the source document and page information used for the answer. Detailed grounding, citation validation, and no-answer behavior are specified in the answer-generation and citations specifications.
- **Acceptance criteria:**
  - **Given** a user has at least one successfully processed supported PDF, **when** they submit a question, **then** the system returns an answer with document and page-level source references.
  - **Given** a document is unsupported, invalid, or not successfully processed, **when** the user submits a question, **then** it is not treated as an eligible source for the answer.
  - **Given** the user's retrieval scope contains no eligible documents, **when** they submit a question, **then** the system does not present content from another workspace as an answer source.
- **Dependencies:** Document validation and ingestion; retrieval and search; answer generation; citations and sources; server-side authorization.
- **Related requirements:** FR-SCOPE-002, FR-ROLE-001, FR-ROLE-002, FR-WORKSPACE-001.

### FR-SCOPE-002 — Support the Version 1 capability boundary

- **Requirement:** The system shall provide the Version 1 capability areas listed in [Section 2.3](#23-version-1-capability-boundary) and shall not represent the Version 1 exclusions in [Section 2.4](#24-version-1-exclusions) as supported capabilities.
- **Priority:** Must
- **Rationale:** A defined release boundary aligns product expectations, implementation planning, and acceptance testing.
- **Preconditions:** The Version 1 scope in this document has been approved before it is used as a release acceptance baseline.
- **Expected behaviour:** Detailed specifications define measurable behavior for included capabilities. Excluded formats and features are not accepted as supported Version 1 use cases.
- **Acceptance criteria:**
  - **Given** an acceptance test checks a capability named in Section 2.3, **when** the corresponding detailed requirement is exercised, **then** the capability is available within its specified limits.
  - **Given** a user submits a scanned PDF, DOCX, or PPTX, **when** the system validates the upload, **then** the file is not accepted as a supported Version 1 document.
  - **Given** the product is assessed for Version 1 scope, **when** features are compared with Sections 2.3 and 2.4, **then** no excluded feature is claimed as a supported Version 1 capability.
- **Dependencies:** Approval of this scope; detailed functional requirements; document validation; acceptance criteria.
- **Related requirements:** FR-SCOPE-001 and all detailed functional requirements for Version 1.

### FR-ROLE-001 — Provide restricted guest access

- **Requirement:** The system shall allow an unauthenticated guest to use a restricted temporary workspace to upload supported documents, query eligible documents, view answers and citations, and delete documents belonging to that workspace, subject to configured limits.
- **Priority:** Must
- **Rationale:** Guest access enables a limited public demonstration without requiring account registration, while isolating guest data and resource consumption.
- **Preconditions:** Guest access is enabled and the system has established the guest's temporary workspace through a server-controlled mechanism.
- **Expected behaviour:** Guest operations are limited to that guest workspace. The workspace is temporary and subject to configured quotas and expiration. A guest cannot access a registered user's workspace or another guest's workspace.
- **Acceptance criteria:**
  - **Given** a guest has an active temporary workspace, **when** the guest uploads a supported PDF within configured limits, **then** the document is associated with that workspace and can be queried after successful processing.
  - **Given** two separate guests have workspaces, **when** either guest lists, selects, queries, or deletes documents, **then** the operation only affects documents owned by that guest's workspace.
  - **Given** a guest exceeds a configured upload or query limit, **when** the guest attempts the limited operation, **then** the system rejects or defers it according to the usage-and-limits specification and does not bypass the limit.
  - **Given** a guest workspace has expired, **when** the guest attempts to use it, **then** access is denied and the system follows the approved expiration and cleanup behavior.
- **Dependencies:** Guest identity and session management; workspace lifecycle and expiration; document management; usage limits; server-side authorization.
- **Related requirements:** FR-SCOPE-001, FR-WORKSPACE-001, FR-WORKSPACE-002.

### FR-ROLE-002 — Provide registered-user personal workspaces

- **Requirement:** The system shall allow an authenticated registered user to maintain a persistent personal workspace for uploading, managing, selecting, querying, and deleting that user's eligible supported documents, and for viewing that user's usage information and document-processing status.
- **Priority:** Must
- **Rationale:** Persistent personal workspaces provide the primary durable experience for users who choose to authenticate.
- **Preconditions:** The user has authenticated through a supported identity provider and the server has resolved the user's identity and workspace ownership.
- **Expected behaviour:** The registered user's operations are limited to the user's personal workspace. Client-provided workspace or tenant identifiers do not independently establish ownership or authorization.
- **Acceptance criteria:**
  - **Given** a registered user has authenticated, **when** the user uploads or manages a document, **then** the operation is associated with the user's server-resolved personal workspace.
  - **Given** a registered user selects documents for a query, **when** the query is processed, **then** retrieval is limited to eligible documents in that user's workspace and selected scope.
  - **Given** a user submits another user's document or workspace identifier, **when** the user requests or queries that resource, **then** the system denies access and returns no information from the other workspace.
  - **Given** a registered user views usage information or processing status, **when** the information is returned, **then** it pertains only to that user's workspace.
- **Dependencies:** OAuth authentication and account identity; server-side ownership resolution; document management; retrieval and search; usage and limits.
- **Related requirements:** FR-SCOPE-001, FR-WORKSPACE-001.

### FR-ROLE-003 — Restrict platform-administrator access to operational duties

- **Requirement:** The system shall authorize platform-administrator operations separately from guest and registered-user operations and shall provide the operational capabilities listed for the administrator in the source baseline, without granting automatic unrestricted access to user document contents.
- **Priority:** Must
- **Rationale:** Operators need sufficient visibility to monitor service health and investigate failures, while user document content remains protected from routine administrative access.
- **Preconditions:** An administrator's identity and authorization have been established by a server-side mechanism. The specific mechanism remains to be defined in the authentication and administration specifications.
- **Expected behaviour:** Authorized administrative operations may cover platform health, aggregate metrics, failed processing jobs, application errors, abusive accounts and guest sessions, and resource usage. Sensitive administrative actions are logged. This requirement does not imply a public administrative dashboard.
- **Acceptance criteria:**
  - **Given** an authorized administrator, **when** they access an operational capability, **then** the system authorizes only the administrative operations assigned to that identity.
  - **Given** a guest or registered user without administrator authorization, **when** they request an administrative operation, **then** the system denies the operation.
  - **Given** an administrator investigates an operational issue, **when** the available operational information is presented, **then** it does not automatically expose unrestricted user document contents.
  - **Given** a sensitive administrative action is performed, **when** it completes or fails, **then** an audit record is produced in accordance with the administration and observability specifications.
- **Dependencies:** Administrator authentication and authorization; administration capabilities; audit logging; observability; security and privacy.
- **Related requirements:** FR-WORKSPACE-001.

### FR-WORKSPACE-001 — Enforce workspace ownership boundaries

- **Requirement:** The system shall assign each registered user one personal tenant and each guest session an isolated temporary tenant, and shall enforce workspace ownership for documents, document versions, extracted content, chunks, retrieval indexes, stored files, processing jobs, and usage records.
- **Priority:** Must
- **Rationale:** Workspace ownership is the basis for protecting user data across application, processing, storage, and retrieval components.
- **Preconditions:** A registered identity or guest workspace has been established by the server.
- **Expected behaviour:** PostgreSQL is the source of truth for application ownership and metadata. Qdrant indexes correspond to authoritative application data. Tenant identity is derived from server-side identity; client-provided tenant IDs cannot independently authorize access. Retrieval filters and selected-document filters do not replace ownership checks.
- **Acceptance criteria:**
  - **Given** resources belonging to two different workspaces, **when** a user performs a document, status, usage, or query operation, **then** only resources belonging to that user's authorized workspace can be observed or changed.
  - **Given** a request contains a tenant identifier inconsistent with the authenticated or guest identity, **when** the request is processed, **then** the server-derived ownership boundary prevails and access to the other tenant's resources is denied.
  - **Given** a retrieval query uses an all-documents or selected-documents scope, **when** retrieval is executed, **then** tenant ownership is enforced in addition to the requested document scope.
  - **Given** workspace-owned data exists in PostgreSQL, Qdrant, object storage, or a processing job, **when** access is attempted, **then** the same workspace boundary is enforced across those components.
- **Dependencies:** Authentication and guest identity; PostgreSQL ownership metadata; Qdrant filtering; object-storage access control; ingestion-job ownership; deletion and guest cleanup behavior.
- **Related requirements:** FR-ROLE-001, FR-ROLE-002, FR-ROLE-003.

### FR-WORKSPACE-002 — Expire guest workspaces

- **Requirement:** The system shall expire guest workspaces after a configurable retention period and shall initiate cleanup of their PostgreSQL records, Qdrant indexes, object-storage files, and temporary processing data.
- **Priority:** Must
- **Rationale:** Expiration limits the lifetime of unauthenticated user data and releases resources used by temporary workspaces.
- **Preconditions:** A retention period and cleanup behavior have been approved and configured.
- **Expected behaviour:** After expiration, the guest workspace is no longer usable. Cleanup must account for the listed data stores and support recovery from partial cleanup failures; the exact completion guarantee and schedule require a separate requirement.
- **Acceptance criteria:**
  - **Given** a guest workspace has not reached its configured expiration time, **when** the guest uses it within configured limits, **then** the workspace remains available.
  - **Given** a guest workspace has reached its configured expiration time, **when** the system processes expiration, **then** further workspace access is denied and cleanup is initiated for each listed data store.
  - **Given** cleanup of one data store fails, **when** cleanup is retried or recovered, **then** the failure is observable and the system can continue cleanup without restoring guest access.
- **Dependencies:** Approved retention period; guest identity; document and job lifecycle; deletion and index-consistency behavior; operational monitoring.
- **Related requirements:** FR-ROLE-001, FR-WORKSPACE-001.

## 4. User Roles and Access Summary

| Role | Workspace | Permitted high-level capabilities | High-level restrictions |
|---|---|---|---|
| Guest User | Isolated temporary tenant/workspace | Upload supported PDFs within limits; query own eligible documents; select documents; view answers and citations; delete own documents | No registered-user or other-guest access; restricted quotas; temporary workspace; no persistent account history |
| Registered User | Persistent personal tenant/workspace | Manage and query own eligible documents; select documents; view answers, citations, processing status, and personal usage information; delete own documents | No access to another user's documents; subject to configured resource and usage limits |
| Platform Administrator | Operational platform scope, not a user document workspace | Monitor health and aggregate metrics; inspect failed jobs and errors; investigate abusive accounts and guest sessions; monitor resource usage | No automatic unrestricted access to document contents; administrative operations require authorization; sensitive actions are logged |

The target audiences in [Section 2.2](#22-intended-audiences) are not additional roles. Frontend visibility is not an authorization boundary; the backend must authorize sensitive operations.

## 5. Engineering Rationale and Alternatives

This section explains the design significance of the scope and role decisions. It is informative and does not add implementation requirements beyond Section 3.

| Decision area | Why it is necessary / problem solved | Alternatives | If excluded | Interactions and complexity/cost |
|---|---|---|---|---|
| PDF-based, cited document Q&A | Defines the product's core user outcome: answers grounded in user-provided documents and verifiable sources | General chatbot without document retrieval; document search without generated answers | The product would not meet its stated document-intelligence purpose | Depends on parsing, chunk provenance, retrieval, generation, and citation validation; increases processing and model-serving complexity |
| Guest and registered-user workspaces | Supports low-friction demonstration and persistent use without mixing their data | Require all users to register; provide only temporary access | Removing guests reduces public trial access; removing registered workspaces prevents durable personal use | Requires separate identity/session paths, retention behavior, quotas, and cleanup operations |
| Tenant ownership and isolation | Prevents one user's documents, indexes, files, jobs, or usage from being exposed to another | Physically separate infrastructure per user; a shared system with enforced logical ownership | Without isolation, cross-user disclosure and unauthorized actions become possible | Ownership must remain consistent across PostgreSQL, Qdrant, object storage, APIs, and background workers; adds authorization and consistency checks |
| Operational administrator role | Enables health monitoring and incident investigation without making operators ordinary content readers | Rely only on infrastructure-provider consoles; provide broader content access to operators | Failures and abuse may be harder to identify or remediate | Requires distinct authorization, auditability, aggregate monitoring, and clear boundaries around user content |
| Explicit Version 1 exclusions | Prevents unsupported formats and future-facing capabilities from being mistaken for release commitments | Include additional formats or collaboration features in Version 1 | Unstated boundaries can expand implementation and acceptance scope | Keeps ingestion and product behavior bounded; adding formats such as OCR-capable scanned PDFs would introduce additional processing and quality concerns |

Storage and deployment constraints stated in the source baseline are retained as context, not re-approved here: a modular monolith; Python/FastAPI backend; React/TypeScript frontend; PostgreSQL as application source of truth; Qdrant retrieval indexes; OCI Object Storage; and Oracle Cloud Infrastructure in Singapore as the primary deployment candidate. These choices must be confirmed against approved architecture documents before implementation.

## 6. Assumptions and Unresolved Questions

### 6.1 Assumptions used in this draft

- The supplied System Requirements Specification v0.1 is the latest requirements baseline available for this task.
- Its stated product scope, roles, and workspace model are treated as draft decisions to preserve, not as approved requirements.
- A guest session can be associated with an isolated server-controlled temporary workspace.
- English, text-based PDFs are the only supported document input for Version 1.
- The architecture details summarized in Section 5 are constraints stated in the supplied baseline, but their approval status has not been independently verified.

### 6.2 Open questions requiring a decision

1. What is the approved guest-workspace retention period, and what measurable cleanup completion guarantee is required?
2. What guest and registered-user quotas apply to uploads, document count, storage, and queries?
3. What file-size and other upload validation limits apply?
4. How are platform administrators authenticated, assigned, and audited?
5. Which administrative actions require elevated approval, and can administrators ever access specific document contents for support or incident response?
6. What observable behavior should users receive when they attempt an unsupported format or exceed a limit?
7. Is cross-encoder reranking approved for Version 1 after evaluation, or should it remain optional?
8. What retention and deletion guarantees apply to registered-user documents, backups, logs, and derived data?
9. Are the stated deployment platform and Singapore region approved constraints or candidate choices?
10. Should email/password authentication be added to the approved Version 1 scope, or remain OAuth-only as stated in the parent scope?

## 7. Conflicts and Source Limitations

- No conflict was identified within the supplied System Requirements Specification v0.1 sections relevant to product scope, roles, and workspaces.
- The attached authentication requirements draft proposes email/password authentication. This conflicts with the earlier parent scope's OAuth-only registered-user authentication statement. The conflict remains unresolved and email/password is not approved by this document.
- The source is marked as a draft/under development. Accordingly, no requirements in this document are marked Approved.
- A separate Master Project Context, approved architecture document, ADR, or repository copy of `system-requirements.md` was not available in the workspace during this task. The supplied SRS text is the only source used; architecture and deployment statements remain subject to confirmation.
- The repository worktree could not be verified because Git reported a dubious-ownership error for `D:\Projects 2026`. No Git configuration was changed.

## 8. Related Documents and Dependencies

### Source document

- `docs/requirements/system-requirements.md` — intended parent requirements baseline; the latest text was supplied in the conversation, and a repository copy was not found.

### Companion specifications to create or update

- `docs/requirements/functional-requirements/authentication-and-user-management.md`
- `docs/requirements/functional-requirements/guest-workspaces.md`
- `docs/requirements/functional-requirements/document-management.md`
- `docs/requirements/functional-requirements/document-ingestion.md`
- `docs/requirements/functional-requirements/retrieval-and-search.md`
- `docs/requirements/functional-requirements/answer-generation.md`
- `docs/requirements/functional-requirements/citations-and-sources.md`
- `docs/requirements/functional-requirements/administration.md`
- `docs/requirements/functional-requirements/usage-and-limits.md`
- `docs/requirements/non-functional-requirements/security-and-privacy.md`
- `docs/requirements/non-functional-requirements/reliability-and-availability.md`
- `docs/requirements/non-functional-requirements/maintainability-and-observability.md`
- `docs/requirements/acceptance/acceptance-criteria.md`
- `docs/requirements/acceptance/requirements-traceability-matrix.md`

These companion documents are dependencies for detailed acceptance and traceability. Their inclusion here does not create or approve them.

## 9. Change Summary

This document extracts and organizes the supplied SRS v0.1 product scope, audience, role, workspace, and ownership decisions into a standalone draft. It adds traceable high-level requirements and observable acceptance criteria, preserves the stated Version 1 exclusions, and records missing approval sources and unresolved decisions. It does not change the source baseline or approve any requirement.
