# Non-Functional Requirements — Security and Privacy

**Document ID:** NFR-SEC-001  
**Version:** 0.1  
**Status:** Draft — Under Development

## 1. Purpose

This document defines cross-cutting security and privacy requirements. It complements, but does not replace, functional authentication and tenant-isolation requirements.

## 2. Requirements

### SEC-001 — Tenant isolation
**Priority:** Must

The system shall enforce tenant isolation across all application and data-access paths.

**Acceptance criteria**
- Tenant identity is derived from trusted server-side context.
- PostgreSQL queries, Qdrant searches, object-storage operations, and background jobs enforce tenant/document ownership.
- Client-supplied tenant identifiers are never accepted as sufficient authorization.
- Cross-tenant access tests cover read, write, delete, retrieval, and job-status operations.

### SEC-002 — Transport security
**Priority:** Must

The system shall protect network communication using HTTPS in production.

**Acceptance criteria**
- Public application traffic is served over HTTPS.
- HTTP is redirected to HTTPS or otherwise prevented from carrying authenticated application traffic.
- Secure cookie attributes are enabled in production.
- Internal service communication is protected according to deployment risk and network boundaries.

### SEC-003 — Secret management
**Priority:** Must

The system shall protect credentials, API keys, OAuth secrets, and database connection details.

**Acceptance criteria**
- Secrets are not committed to source control.
- Secrets are not returned to clients or written to ordinary logs.
- Production configuration uses an approved secret-injection mechanism.
- Exposed secrets can be rotated.

### SEC-004 — Password protection
**Priority:** Must

The system shall store passwords using a dedicated password-hashing algorithm and appropriate parameters.

**Acceptance criteria**
- Passwords are never stored in plaintext or reversibly encrypted for login verification.
- Hashing parameters are configurable and reviewed.
- Password comparison uses a safe verification function.
- Passwords are excluded from logs and telemetry.

### SEC-005 — OAuth security
**Priority:** Must

The system shall validate OAuth authentication and account-linking flows.

**Acceptance criteria**
- OAuth state and applicable protocol protections are validated.
- Provider identity is based on a stable provider subject/ID, not email alone.
- Redirect URIs are restricted to configured values.
- Account linking requires an authenticated existing account and proof of control of the additional provider identity.
- Provider tokens are not exposed to frontend code unless explicitly required and justified.

### SEC-006 — Session protection
**Priority:** Must

The system shall protect authenticated session credentials.

**Acceptance criteria**
- Session cookies are HTTP-only and Secure in production.
- SameSite policy is configured.
- Session identifiers are unpredictable and invalidated on logout.
- Session lifetime and renewal policy are documented.
- CSRF protections are applied where required by the selected cookie/session design.

### SEC-007 — Input and file validation
**Priority:** Must

The system shall validate untrusted user input and uploaded files.

**Acceptance criteria**
- API input is schema-validated.
- File type is checked beyond filename extension.
- File size and processing limits are enforced.
- Content is treated as untrusted, including text extracted from PDFs.
- Prompt-injection-like instructions inside documents are treated as document content, not system instructions.

### SEC-008 — Data minimization
**Priority:** Must

The system shall collect and retain only data needed for platform functionality, security, and approved operations.

**Acceptance criteria**
- Data categories and purposes are documented.
- Logs avoid unnecessary personal data and document contents.
- Retention and deletion policies are defined.
- Hosted inference provider data handling is reviewed before sending user document content.

### SEC-009 — Secure object access
**Priority:** Must

The system shall prevent unauthorized access to stored original documents.

**Acceptance criteria**
- Original objects are private by default.
- Access is mediated by backend authorization or short-lived authorized access mechanisms.
- Object keys are not treated as authorization secrets.
- Tenant ownership is verified before retrieval or deletion.

### SEC-010 — Least privilege
**Priority:** Must

The system shall grant services and operators only the permissions required for their responsibilities.

**Acceptance criteria**
- Database, object storage, and infrastructure credentials use scoped permissions where supported.
- Worker permissions are limited to required operations.
- Administrative actions are role-restricted and audited.
- Development and production credentials are separated.

### SEC-011 — Security event logging
**Priority:** Must

The system shall record relevant security events without logging secrets or unnecessary private content.

**Acceptance criteria**
- Authentication failures, authorization denials, administrative actions, and significant security events are recorded.
- Logs include useful timestamps and correlation identifiers.
- Logs are access-controlled.
- Sensitive fields are redacted.

## 3. Security testing

Before release, test:
- Cross-tenant access attempts
- IDOR-style document and job access
- Session fixation and invalidation behaviour
- CSRF exposure for cookie-authenticated state changes
- OAuth state/redirect validation
- Malformed and oversized PDF uploads
- Prompt injection in document text
- Secret leakage in logs and error responses
- Rate-limit bypass through concurrency

## 4. Open decisions

- Threat model and security review depth
- Session/CSRF implementation details
- Data retention periods
- Hosted provider data-processing constraints
- Encryption-at-rest responsibilities across managed services
- Audit-log retention and access policy
