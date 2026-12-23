# Functional Requirements - Authentication and User Management

| Attribute | Details |
|---|---|
| Document | Authentication and User Management |
| Project | Document Intelligence Platform |
| Version | 0.2 |
| Status | Draft - Under Development |
| Last updated | 2026-12-23 |
| Source baseline | Accepted architecture decisions ADR 0009 and ADR 0013; requirements pack v0.1 |
| Parent document | `docs/requirements/product-scope-and-user-roles.md`; the indexed `system-requirements.md` is not present in the repository |

## 1. Purpose

This document specifies draft functional requirements for Google and GitHub OAuth registration and login, authenticated sessions, account management, authentication security, and authorization. Restricted guest access is an additional access path; its session and temporary-workspace lifecycle is specified in `guest-workspaces.md`.

The authentication methods in this document follow accepted ADR 0009: registered users use Google or GitHub OAuth, and the platform does not provide email/password authentication. Requirements remain Draft and shall not be marked Approved without explicit approval.

## 2. Scope

The scope includes:

- Google and GitHub OAuth registration and login for registered users.
- Restricted guest access as a separate, unauthenticated path, with detailed behavior delegated to `guest-workspaces.md`.
- Explicit OAuth identity linking and unlinking.
- Session creation, security, expiration, and logout.
- Basic account information and account deletion.
- OAuth request and callback validation.
- Authentication abuse protection.
- Server-derived identity and personal tenant association for registered users.
- Registered-user and platform-administrator authorization.

Out of scope for Version 1:

- Email/password registration, login, and platform-managed password credentials.
- Mandatory email verification.
- Multi-factor authentication.
- Advanced suspicious-login detection.
- Complex account recovery.
- SAML, LDAP, or other enterprise identity providers.
- Advanced device and session-management dashboards.
- Automated account merging by matching email addresses.

## 3. Approved Architecture Constraints

Accepted ADR 0009 and the system architecture specify Google OAuth, GitHub OAuth, and restricted, expiring guest access. They explicitly exclude platform passwords and prohibit automatic account linking based on email. The architecture also requires server-side sessions and tenant identity derived from trusted server-side context.

This document applies those binding constraints. It does not treat the earlier email/password proposal as an unresolved product choice. Detailed requirement behaviors remain Draft pending review and approval. Guest workspace lifecycle and limits remain specified in `guest-workspaces.md` and `usage-and-limits.md`.

## 4. Draft Requirements

### FR-AUTH-002 - Google OAuth Registration

- **Requirement:** The system shall allow a new user to register by completing Google OAuth authentication.
- **Priority:** Must
- **Rationale:** Google OAuth provides account creation without requiring platform-managed passwords.
- **Preconditions:** Google OAuth is configured with the approved redirect address and minimum required provider scopes.
- **Expected behaviour:** The system redirects the user to Google, validates the provider response, resolves the stable Google subject identifier, creates a platform account and personal tenant only for an unregistered identity, and establishes an authenticated session.
- **Acceptance criteria:**
  - **Given** an unregistered Google identity completes authorization, **when** the backend validates the identity, **then** it creates one platform account and one personal tenant.
  - **Given** an existing Google identity authenticates, **when** provider identity resolution completes, **then** the system reuses the existing account and does not create a duplicate account or tenant.
  - **Given** the OAuth response is invalid or the verification fails, **when** authentication is processed, **then** no account or session is created.
- **Dependencies:** Google OAuth configuration; provider identity validation; session management; FR-AUTH-018.
- **Related requirements:** FR-AUTH-005, FR-AUTH-006, FR-AUTH-009, FR-AUTH-018.

### FR-AUTH-003 - GitHub OAuth Registration

- **Requirement:** The system shall allow a new user to register by completing GitHub OAuth authentication.
- **Priority:** Must
- **Rationale:** GitHub OAuth provides a second approved OAuth registration and login path.
- **Preconditions:** GitHub OAuth is configured with the approved redirect address and minimum required provider scopes.
- **Expected behaviour:** The system redirects the user to GitHub, validates the provider response, resolves the stable GitHub subject identifier, creates a platform account and personal tenant only for an unregistered identity, and establishes an authenticated session.
- **Acceptance criteria:**
  - **Given** an unregistered GitHub identity completes authorization, **when** the backend validates the identity, **then** it creates one platform account and one personal tenant.
  - **Given** an existing GitHub identity authenticates, **when** provider identity resolution completes, **then** the system reuses the existing account and does not create a duplicate account or tenant.
  - **Given** the OAuth response is invalid or verification fails, **when** authentication is processed, **then** no account or session is created.
- **Dependencies:** GitHub OAuth configuration; provider identity validation; session management; FR-AUTH-018.
- **Related requirements:** FR-AUTH-005, FR-AUTH-006, FR-AUTH-009, FR-AUTH-018.

### FR-AUTH-005 - OAuth Login

- **Requirement:** The system shall allow an existing user to authenticate with a linked Google or GitHub identity.
- **Priority:** Must
- **Rationale:** OAuth login must reuse the provider identity associated with the platform account without creating duplicates or silently linking accounts.
- **Preconditions:** The provider identity is linked to an active platform account.
- **Expected behaviour:** The backend validates the provider response and resolves the provider subject to the corresponding account. An unrecognized identity follows the registration process and is not linked solely by email address.
- **Acceptance criteria:**
  - **Given** a linked provider identity completes authorization, **when** provider verification succeeds, **then** the corresponding platform session is created.
  - **Given** an unrecognized provider identity completes authorization, **when** login processing occurs, **then** registration is offered or performed according to FR-AUTH-002 or FR-AUTH-003 rather than silently linking by email.
  - **Given** provider verification fails, **when** login is attempted, **then** no session is created.
- **Dependencies:** FR-AUTH-002, FR-AUTH-003, FR-AUTH-006.
- **Related requirements:** FR-AUTH-009, FR-AUTH-018.

### FR-AUTH-006 - Explicit OAuth Account Linking

- **Requirement:** The system should allow an authenticated user to explicitly link an additional supported OAuth identity after verifying ownership of that identity. The system shall not link accounts automatically because their email addresses match.
- **Priority:** Should
- **Rationale:** Explicit linking prevents identity takeover based only on shared email addresses.
- **Preconditions:** The user is authenticated; the provider is supported; ownership of the provider identity is verified.
- **Expected behaviour:** The backend records the provider identity to the authenticated account. Email matching alone is insufficient. One provider identity shall not be associated with multiple platform accounts.
- **Acceptance criteria:**
  - **Given** an authenticated user initiates linking, **when** provider ownership is verified, **then** the provider identity is associated with that account.
  - **Given** an OAuth identity has the same email address as an existing account, **when** the identity authenticates, **then** the system does not automatically link it to that account.
  - **Given** two accounts share an email address but only one account initiated linking, **when** linking is attempted, **then** matching email addresses alone do not authorize the link.
  - **Given** a provider identity is already linked to another account, **when** the user attempts to link it, **then** the system rejects the operation.
  - **Given** linked identities exist, **when** the user views account information, **then** the connected providers are displayed.
- **Dependencies:** FR-AUTH-005, FR-AUTH-013.
- **Related requirements:** FR-AUTH-007, FR-AUTH-019.

### FR-AUTH-007 - OAuth Account Unlinking

- **Requirement:** The system should allow an authenticated user to unlink a previously linked OAuth provider.
- **Priority:** Should
- **Rationale:** Users may remove a provider association, but the unlink operation must not strand the account or remove account data.
- **Preconditions:** The user is authenticated and at least one usable Google or GitHub identity remains linked.
- **Expected behaviour:** The backend removes the provider association without deleting the platform account or other data. Unlinked identities cannot authenticate to that account.
- **Acceptance criteria:**
  - **Given** an authenticated user unlinks a provider, **when** the provider is not the user's last usable OAuth identity, **then** the association is removed.
  - **Given** unlinking would remove the last usable OAuth identity, **when** the user attempts unlinking, **then** the system rejects the operation.
  - **Given** unlinking succeeds, **when** the old provider identity is used for login, **then** it no longer authenticates to the platform account.
- **Dependencies:** FR-AUTH-006; at least one usable OAuth identity must remain linked to the account.
- **Related requirements:** FR-AUTH-013.

### FR-AUTH-009 - Authenticated Session Creation

- **Requirement:** The system shall create a server-validated authenticated session after successful Google or GitHub OAuth authentication.
- **Priority:** Must
- **Rationale:** Protected requests require a consistent, backend-verifiable representation of user identity.
- **Preconditions:** Authentication succeeds and the account is active.
- **Expected behaviour:** The backend associates the session with the correct platform user and independently validates it on protected requests.
- **Acceptance criteria:**
  - **Given** a valid authentication event occurs, **when** the authentication flow completes, **then** one authenticated session is created for the platform user.
  - **Given** a protected request includes a session credential, **when** the backend processes the request, **then** the session is independently validated.
  - **Given** authentication fails, **when** the flow completes, **then** no authenticated session is created.
- **Dependencies:** FR-AUTH-002, FR-AUTH-003, FR-AUTH-005.
- **Related requirements:** FR-AUTH-010, FR-AUTH-011, FR-AUTH-012.

### FR-AUTH-010 - Session Security

- **Requirement:** The system shall protect authenticated sessions from exposure or unauthorized use.
- **Priority:** Must
- **Rationale:** Session credentials are bearer credentials and require secure transmission and browser storage controls.
- **Preconditions:** An authentication session is created.
- **Expected behaviour:** Sessions are validated server-side and use cookies with `Secure`, `HttpOnly`, and `SameSite=Lax` attributes. Production authentication endpoints use HTTPS, and cookie-authenticated state-changing requests receive the architecture-defined CSRF protection.
- **Acceptance criteria:**
  - **Given** a session cookie is issued, **when** delivered to the browser, **then** the cookie uses HTTP-only storage and the configured production security attributes.
  - **Given** protected application code is executed in the browser, **when** JavaScript attempts to read the session credential, **then** the credential is not available to frontend JavaScript.
  - **Given** authentication occurs in production, **when** the endpoint receives or sends session credentials, **then** the connection uses HTTPS.
- **Dependencies:** Approved session storage and cookie configuration.
- **Related requirements:** FR-AUTH-009, FR-AUTH-011, FR-AUTH-012.

### FR-AUTH-011 - Logout

- **Requirement:** The system shall allow an authenticated user to terminate the user's current session.
- **Priority:** Must
- **Rationale:** Users require a reliable way to end authenticated access on a browser or shared environment.
- **Preconditions:** The user has an active authenticated session.
- **Expected behaviour:** The backend invalidates the corresponding server-side session and the browser clears the authentication cookie.
- **Acceptance criteria:**
  - **Given** an authenticated user initiates logout, **when** logout completes, **then** the server-side session is invalidated.
  - **Given** logout completes, **when** the browser receives the response, **then** the authentication cookie is cleared.
  - **Given** a request uses the invalidated session, **when** a protected endpoint validates it, **then** the request is rejected.
- **Dependencies:** FR-AUTH-009, FR-AUTH-010.
- **Related requirements:** FR-AUTH-012.

### FR-AUTH-012 - Session Expiration

- **Requirement:** The system shall expire authenticated sessions after the approved configurable session lifetime.
- **Priority:** Must
- **Rationale:** Session expiration limits the duration of unauthorized access from a lost or stolen browser session.
- **Preconditions:** A session lifetime is configured.
- **Expected behaviour:** Expired sessions cannot access protected resources and require re-authentication.
- **Acceptance criteria:**
  - **Given** a session reaches its configured lifetime, **when** a protected request uses that session, **then** access is denied.
  - **Given** the session lifetime configuration is changed, **when** sessions are evaluated after restart or policy reload, **then** newly authenticated sessions use the approved configured lifetime.
- **Dependencies:** FR-AUTH-009, FR-AUTH-010.
- **Related requirements:** FR-AUTH-011.

### FR-AUTH-013 - Account Information

- **Requirement:** The system should allow an authenticated user to view basic account information, including connected authentication providers and an email address only when one is available from a verified provider profile.
- **Priority:** Should
- **Rationale:** Account visibility helps users review available login methods and linked identities.
- **Preconditions:** The user is authenticated and the account exists.
- **Expected behaviour:** The system returns account information only for the authenticated account.
- **Acceptance criteria:**
  - **Given** an authenticated user requests account information, **when** the account exists, **then** the system returns that user's connected providers and any available verified profile email without treating email as a platform login credential.
  - **Given** a user requests account information for another account, **when** the request is processed, **then** access is denied.
- **Dependencies:** FR-AUTH-006.
- **Related requirements:** FR-AUTH-007.

### FR-AUTH-014 - Account Deletion

- **Requirement:** The system shall allow only the authenticated account owner to initiate deletion of that user's account.
- **Priority:** Must
- **Rationale:** Account deletion is a user-controlled privacy capability and must revoke access to private resources.
- **Preconditions:** The user is authenticated. Deletion cleanup behavior is defined for the personal tenant and associated resources.
- **Expected behaviour:** The system prevents further authentication and executes or schedules cleanup of associated personal tenant data. The operation does not leave private resources accessible.
- **Acceptance criteria:**
  - **Given** an authenticated account owner initiates deletion, **when** deletion succeeds, **then** the account cannot authenticate.
  - **Given** a user attempts to delete another account, **when** authorization is checked, **then** the operation is denied.
  - **Given** deletion completes or is in its approved recovery process, **when** private resources are requested, **then** no deleted account resource remains accessible.
- **Dependencies:** FR-AUTH-018; document, tenant, object-storage, Qdrant, and job deletion requirements.
- **Related requirements:** FR-AUTH-019.

### FR-AUTH-016 - OAuth Request and Callback Validation

- **Requirement:** The system shall validate Google and GitHub OAuth initiation and callback data before creating, linking, or authenticating an account.
- **Priority:** Must
- **Rationale:** OAuth validation prevents forged or malformed provider responses from establishing an account identity or authenticated session.
- **Preconditions:** The relevant OAuth provider is configured with approved redirect addresses and protocol protections.
- **Expected behaviour:** The backend validates the OAuth response and applicable state, redirect, and provider-subject checks before accepting the identity, and uses PKCE where supported by the provider flow. It does not use email alone to identify or link accounts.
- **Acceptance criteria:**
  - **Given** an OAuth callback has missing, invalid, or mismatched protocol data, **when** the callback is processed, **then** authentication is rejected and no session is created.
  - **Given** a valid callback identifies a provider subject, **when** identity resolution occurs, **then** the identity is resolved using the provider and stable subject identifier.
  - **Given** OAuth request data is malformed, **when** validation fails, **then** the response does not disclose secrets or sensitive implementation details.
- **Dependencies:** Google and GitHub OAuth configuration; FR-AUTH-002, FR-AUTH-003, FR-AUTH-005.
- **Related requirements:** FR-AUTH-006, FR-AUTH-009; NFR-SEC-005.

### FR-AUTH-017 - Basic Authentication Abuse Protection

- **Requirement:** The system shall apply configurable rate limiting to authentication endpoints to restrict repeated unauthorized attempts.
- **Priority:** Must
- **Rationale:** Basic abuse protection reduces automated OAuth abuse and repeated unauthorized authentication attempts.
- **Preconditions:** Rate-limit scope and thresholds are approved and configured.
- **Expected behaviour:** Repeated registered-user authentication requests exceeding the configured limit are restricted. Guest access creation and guest usage controls are specified in `guest-workspaces.md` and `usage-and-limits.md`.
- **Acceptance criteria:**
  - **Given** repeated requests exceed the approved authentication rate limit, **when** another request is submitted, **then** the system restricts the attempt.
  - **Given** OAuth authentication is rate-limited, **when** the response is returned, **then** it does not disclose account-registration or provider-identity details.
  - **Given** a request is below the configured limit, **when** authentication is attempted, **then** normal validation occurs.
- **Dependencies:** Approved rate-limit thresholds and abuse-control infrastructure.
- **Related requirements:** FR-AUTH-005, FR-AUTH-016; guest controls in `guest-workspaces.md`.

### FR-AUTH-018 - User Identity and Tenant Association

- **Requirement:** The system shall associate each registered user with exactly one personal tenant and derive tenant authorization from authenticated server-side identity.
- **Priority:** Must
- **Rationale:** Tenant association is the authorization root for all registered-user data and prevents client-controlled tenant selection.
- **Preconditions:** Account creation and tenant creation complete successfully.
- **Expected behaviour:** Each registered user has one personal tenant. Backend code resolves the tenant from the authenticated user context. Client-supplied tenant identifiers do not independently establish ownership.
- **Acceptance criteria:**
  - **Given** a registered account is created, **when** registration completes, **then** exactly one personal tenant is associated with the account.
  - **Given** a request includes a client-supplied tenant identifier, **when** authorization is checked, **then** the server-derived identity and ownership determine access.
  - **Given** a user requests resources in another tenant, **when** tenant authorization is enforced, **then** access is denied.
- **Dependencies:** FR-AUTH-002, FR-AUTH-003, FR-AUTH-005; PostgreSQL tenant ownership metadata.
- **Related requirements:** FR-AUTH-019.

### FR-AUTH-019 - Role-Based Authorization

- **Requirement:** The system shall enforce role-based authorization for registered users and platform administrators in every protected backend operation.
- **Priority:** Must
- **Rationale:** Frontend visibility is not a security boundary, and administrative operations must not be available to normal users.
- **Preconditions:** The account role and permission assignment are available on the server.
- **Expected behaviour:** Registered-user operations remain in the user's authorized personal scope. Administrator operations require appropriate administrator authorization and are independently validated by the backend.
- **Acceptance criteria:**
  - **Given** a normal registered user requests an administrative operation, **when** backend authorization is evaluated, **then** the operation is denied.
  - **Given** an authorized platform administrator requests an allowed administrative operation, **when** role checks pass, **then** the operation is permitted.
  - **Given** a role or permission is changed, **when** a later protected request is evaluated, **then** authorization uses the current server-side role and permission state.
- **Dependencies:** FR-AUTH-018; administrator authorization design.
- **Related requirements:** FR-AUTH-006, FR-AUTH-014.

## 5. Engineering Rationale and Alternatives

| Decision area | Why it is necessary | Alternatives | Impact if excluded | Interaction and cost |
|---|---|---|---|---|
| Google and GitHub OAuth | Provides the two approved registered-user authentication paths without platform-managed passwords | Own password authentication; enterprise SSO | Users cannot register with the approved V1 providers if excluded | Requires provider configuration, callback validation, and stable provider-subject identity |
| Restricted guest access | Enables a low-friction trial without creating a registered account | Require registration for all access | Removes the approved guest path | Requires isolated temporary sessions, limits, and expiry/cleanup; detailed requirements are in `guest-workspaces.md` |
| No automatic linking by email | Prevents identity takeover or accidental account merging when provider email values match | Automatically merge matching emails | Matching or unverified email data could join separate identities | Provider identity must use provider plus stable subject; explicit linking, if supported, requires proof of control |
| Server-side sessions | Supports backend validation, revocation, and server-derived tenant identity | Client-trusted identity or stateless tokens | Weakens session revocation and risks trusting client-selected tenant context | Requires session storage, expiration, secure cookie configuration, and CSRF controls |
| Tenant-derived server identity | Makes tenant ownership independent of request-supplied identifiers | Rely on client tenant IDs | Cross-tenant access risk | Requires consistent context propagation across APIs and background operations |
| Role-based authorization | Separates regular-user and administrator capabilities | Single role; infrastructure-only administration | Unauthorized administrative access or missing operational control | Requires role assignment, permission checks, and audit integration |

Guest session retention and usage values remain configurable or TBD as specified in the guest and usage requirements. The system architecture's stated defaults are architectural inputs, not new values introduced by this document.

## 5.1 Superseded Requirement History

The following earlier draft requirements are retained here for traceability. They are superseded by accepted ADR 0009 and are not active requirements:

| Requirement ID | Earlier title | Disposition | Replaced by |
|---|---|---|---|
| FR-AUTH-001 | Email and Password Registration | Superseded; email/password registration is outside V1 | FR-AUTH-002, FR-AUTH-003 |
| FR-AUTH-004 | Email and Password Login | Superseded; registered-user login uses Google or GitHub OAuth | FR-AUTH-005 |
| FR-AUTH-008 | Immediate Email Account Activation | Superseded; no platform email/password account is created | FR-AUTH-002, FR-AUTH-003 |
| FR-AUTH-015 | Secure Password Storage | Superseded; the platform does not store authentication passwords | ADR 0009 |

FR-AUTH-016 retains its identifier for authentication validation, but now applies to OAuth initiation and callback validation only; its earlier email/password validation criteria are superseded.

## 6. Open Decisions

| Decision | Current direction | Approval status |
|---|---|---|
| Email/password authentication | Excluded from V1 by accepted ADR 0009 | Not an open decision; changes require a superseding architecture decision |
| Google OAuth | Approved registered-user provider under ADR 0009 | Provider configuration and minimum scopes remain to be specified |
| GitHub OAuth | Approved registered-user provider under ADR 0009 | Provider configuration and minimum scopes remain to be specified |
| Guest access | Approved restricted, expiring access path under ADR 0009 | Lifecycle details are specified in `guest-workspaces.md`; values still marked TBD require approval |
| Explicit OAuth account linking | Automatic linking by email is prohibited; explicit linking is only a Should-level draft requirement | Confirm whether explicit user-initiated linking is in V1 |
| Session storage | Server-side session; secure cookie behavior follows the system architecture | Storage details require technical design consistent with the architecture |
| Registered-user session lifetime | Configurable session expiration | Exact duration not decided |
| Authentication rate-limit thresholds | Configurable | Not decided |
| Account deletion cleanup | Coordinate with document and tenant lifecycle | Not decided |

## 7. Assumptions

- The accepted architecture and ADR 0009 are binding for authentication method and tenant identity behavior.
- Requirement-level behaviors in this document remain Draft and require explicit approval.
- Guest access is a separate temporary identity/session path, not a registered-user account; detailed behavior belongs to `guest-workspaces.md`.
- An email supplied by an OAuth provider is profile data only and is not sufficient to authenticate or link accounts.
- Explicit OAuth account linking, if approved, requires proof of control of the additional provider identity.
- Frontend controls do not replace backend authorization.

## 8. Related Documents and Dependencies

- `docs/architecture/system-architecture.md` and `docs/architecture/decisions/0009-tenancy-and-auth.md` - binding authentication, session, and tenant-isolation decisions.
- `docs/requirements/system-requirements.md` - intended parent SRS; the requirements index reports that this file is not present in the repository.
- `docs/requirements/product-scope-and-user-roles.md` - scope and role baseline.
- `docs/requirements/functional-requirements/guest-workspaces.md` - guest authentication and temporary workspace behavior.
- `docs/requirements/functional-requirements/document-management.md` - account and document deletion dependencies.
- `docs/requirements/non-functional-requirements/security-and-privacy.md` - session, OAuth, authorization, and privacy controls.
- `docs/requirements/acceptance/acceptance-criteria.md` - cross-document authentication acceptance scenarios.
- `docs/requirements/acceptance/requirements-traceability-matrix.md` - requirement-to-test traceability.

Review the listed architecture decisions and dependent requirements before technical design or approval.

## 9. Cross-Document Consistency

This document now follows ADR 0009. The following existing requirements documents still contain statements inconsistent with that decision and were not changed as part of this document-only update:

- `product-scope-and-user-roles.md` still labels email/password a proposed V1 addition and lists it as an open question.
- `non-functional-requirements/security-and-privacy.md` still requires password hashing in SEC-004.
- `acceptance/acceptance-criteria.md` still includes email/password in AC-001.
- `docs/requirements/README.md` still describes email/password as pending conflict resolution.

These are documentation consistency gaps, not changes to ADR 0009. Update the dependent documents before treating the requirements pack as a consistent baseline.
