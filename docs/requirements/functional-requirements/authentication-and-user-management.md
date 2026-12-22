# Functional Requirements - Authentication and User Management

| Attribute | Details |
|---|---|
| Document | Authentication and User Management |
| Project | Document Intelligence Platform |
| Version | 0.1 |
| Status | Draft - Under Development |
| Last updated | 2026-12-22 |
| Source baseline | `Pasted text #1.txt`, supplied 2026-12-22 |
| Parent document | `docs/requirements/system-requirements.md` |

## 1. Purpose

This document specifies the proposed functional requirements for user registration, login, OAuth identity linking, sessions, basic account management, authentication security, and authorization for registered users and platform administrators.

These requirements are draft requirements because the source document is marked Draft - Under Development. The requirements shall not be implemented or marked approved without explicit approval.

## 2. Scope

The scope includes:

- Email/password and Google/GitHub OAuth registration.
- Email/password login and OAuth login.
- Explicit OAuth identity linking and unlinking.
- Session creation, security, expiration, and logout.
- Basic account information and account deletion.
- Password storage and authentication input validation.
- Authentication abuse protection.
- Personal tenant association.
- Registered-user and platform-administrator authorization.

Guest identity and temporary workspace lifecycle are outside this document and depend on `guest-workspaces.md`.

Out of scope for Version 1:

- Mandatory email verification.
- Email/password reset and recovery.
- Multi-factor authentication.
- Advanced suspicious-login detection.
- Complex account recovery.
- SAML, LDAP, or other enterprise identity providers.
- Advanced device and session-management dashboards.
- Automated account merging by matching email addresses.

## 3. Source Conflict and Open Decision

The attached authentication draft proposes Email/Password, Google OAuth, and GitHub OAuth authentication.

The earlier supplied `system-requirements.md` v0.1 names Google and GitHub OAuth for registered users but does not explicitly approve Email/Password authentication. It also identifies authentication and user management as a category requiring further specification.

This conflict is material to product scope and account management. The requirements below therefore treat Email/Password authentication as **Proposed** until it is approved. Google and GitHub OAuth remain the OAuth methods listed in the parent scope.

No document shall mark this conflict resolved without an explicit user decision.

## 4. Draft Requirements

### FR-AUTH-001 - Email and Password Registration

- **Requirement:** The system shall allow a new user to register using a valid email address and a password that satisfies the approved password policy.
- **Priority:** Must
- **Rationale:** Provides a registration path when an OAuth provider is unavailable or when email/password authentication is selected as a supported access method.
- **Preconditions:** Email/password registration is approved for Version 1. The password policy and account activation behavior are approved.
- **Expected behaviour:** The system validates the request, rejects duplicate active or usable accounts, securely hashes the password, creates an active account, and associates the account with one personal tenant.
- **Acceptance criteria:**
  - **Given** a new user submits a correctly formatted email and an acceptable password, **when** registration succeeds, **then** the account is active and has one personal tenant.
  - **Given** the email already belongs to a registered or usable account, **when** the user submits the registration, **then** the system rejects the registration without disclosing a separate account existence condition.
  - **Given** the email or password is invalid, **when** registration is submitted, **then** the system rejects the request without creating an account or tenant.
  - **Given** registration creates an account, **when** password data is stored, **then** no plaintext password is stored.
- **Dependencies:** Password policy; password-hashing design; PostgreSQL account and tenant records; FR-AUTH-018.
- **Related requirements:** FR-AUTH-004, FR-AUTH-008, FR-AUTH-015, FR-AUTH-016, FR-AUTH-018.

### FR-AUTH-002 - Google OAuth Registration

- **Requirement:** The system shall allow a new user to register by completing Google OAuth authentication.
- **Priority:** Must
- **Rationale:** Google OAuth provides account creation without requiring platform-managed passwords.
- **Preconditions:** Google OAuth configuration and provider scopes are approved. Google redirects and provider responses are available.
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
- **Preconditions:** GitHub OAuth configuration and provider scopes are approved. GitHub redirects and provider responses are available.
- **Expected behaviour:** The system redirects the user to GitHub, validates the provider response, resolves the stable GitHub subject identifier, creates a platform account and personal tenant only for an unregistered identity, and establishes an authenticated session.
- **Acceptance criteria:**
  - **Given** an unregistered GitHub identity completes authorization, **when** the backend validates the identity, **then** it creates one platform account and one personal tenant.
  - **Given** an existing GitHub identity authenticates, **when** provider identity resolution completes, **then** the system reuses the existing account and does not create a duplicate account or tenant.
  - **Given** the OAuth response is invalid or verification fails, **when** authentication is processed, **then** no account or session is created.
- **Dependencies:** GitHub OAuth configuration; provider identity validation; session management; FR-AUTH-018.
- **Related requirements:** FR-AUTH-005, FR-AUTH-006, FR-AUTH-009, FR-AUTH-018.

### FR-AUTH-004 - Email and Password Login

- **Requirement:** The system shall allow a registered active user to authenticate using the user's registered email address and password.
- **Priority:** Must
- **Rationale:** Supports the proposed email/password authentication method and prevents unapproved access to personal workspaces.
- **Preconditions:** Email/password authentication is approved. The account has usable credentials and is active.
- **Expected behaviour:** The backend validates credentials and account status. Valid credentials create an authenticated session. Invalid credentials return a generic authentication error.
- **Acceptance criteria:**
  - **Given** an active account submits its correct registered credentials, **when** validation succeeds, **then** an authenticated session is created.
  - **Given** a credential is incorrect, **when** login is attempted, **then** the system returns a generic authentication error.
  - **Given** an email address is unknown or known, **when** authentication fails, **then** the response discloses no account-registration status.
  - **Given** an inactive or disabled account submits correct credentials, **when** login is attempted, **then** authentication is denied.
- **Dependencies:** FR-AUTH-001, FR-AUTH-015, FR-AUTH-017.
- **Related requirements:** FR-AUTH-009, FR-AUTH-012, FR-AUTH-019.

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

- **Requirement:** The system shall allow an authenticated user to explicitly link an additional supported OAuth identity after verifying ownership of that identity.
- **Priority:** Must
- **Rationale:** Explicit linking prevents identity takeover based only on shared email addresses.
- **Preconditions:** The user is authenticated; the provider is supported; ownership of the provider identity is verified.
- **Expected behaviour:** The backend records the provider identity to the authenticated account. Email matching alone is insufficient. One provider identity shall not be associated with multiple platform accounts.
- **Acceptance criteria:**
  - **Given** an authenticated user initiates linking, **when** provider ownership is verified, **then** the provider identity is associated with that account.
  - **Given** two accounts share an email address but only one account initiated linking, **when** linking is attempted, **then** matching email addresses alone do not authorize the link.
  - **Given** a provider identity is already linked to another account, **when** the user attempts to link it, **then** the system rejects the operation.
  - **Given** linked identities exist, **when** the user views account information, **then** the connected providers are displayed.
- **Dependencies:** FR-AUTH-005, FR-AUTH-013.
- **Related requirements:** FR-AUTH-007, FR-AUTH-019.

### FR-AUTH-007 - OAuth Account Unlinking

- **Requirement:** The system should allow an authenticated user to unlink a previously linked OAuth provider.
- **Priority:** Should
- **Rationale:** Users may remove a provider association, but the unlink operation must not strand the account or remove account data.
- **Preconditions:** The user is authenticated and at least one usable authentication method remains.
- **Expected behaviour:** The backend removes the provider association without deleting the platform account or other data. Unlinked identities cannot authenticate to that account.
- **Acceptance criteria:**
  - **Given** an authenticated user unlinks a provider, **when** the provider is not the user's last usable authentication method, **then** the association is removed.
  - **Given** unlinking would remove the last usable authentication method, **when** the user attempts unlinking, **then** the system rejects the operation.
  - **Given** unlinking succeeds, **when** the old provider identity is used for login, **then** it no longer authenticates to the platform account.
- **Dependencies:** FR-AUTH-004, FR-AUTH-006.
- **Related requirements:** FR-AUTH-013.

### FR-AUTH-008 - Immediate Email Account Activation

- **Requirement:** The system shall activate a newly registered Email/Password account immediately after successful registration, without requiring mandatory email verification in Version 1.
- **Priority:** Must
- **Rationale:** The source baseline excludes mandatory email verification and permits immediate account access for the initial release.
- **Preconditions:** Email/password registration is approved.
- **Expected behaviour:** A successful registration creates an active account that can access its personal workspace according to normal authentication and tenant authorization.
- **Acceptance criteria:**
  - **Given** email/password registration succeeds, **when** account creation completes, **then** the account is active.
  - **Given** the account is immediately active, **when** the user authenticates with valid credentials, **then** access to the personal workspace is permitted.
  - **Given** mandatory email verification is configured, **when** Version 1 account creation occurs, **then** it is not required to activate the account.
- **Dependencies:** FR-AUTH-001, FR-AUTH-018.
- **Related requirements:** FR-AUTH-011, FR-AUTH-012.

### FR-AUTH-009 - Authenticated Session Creation

- **Requirement:** The system shall create a server-validated authenticated session after successful Email/Password or OAuth authentication.
- **Priority:** Must
- **Rationale:** Protected requests require a consistent, backend-verifiable representation of user identity.
- **Preconditions:** Authentication succeeds and the account is active.
- **Expected behaviour:** The backend associates the session with the correct platform user and independently validates it on protected requests.
- **Acceptance criteria:**
  - **Given** a valid authentication event occurs, **when** the authentication flow completes, **then** one authenticated session is created for the platform user.
  - **Given** a protected request includes a session credential, **when** the backend processes the request, **then** the session is independently validated.
  - **Given** authentication fails, **when** the flow completes, **then** no authenticated session is created.
- **Dependencies:** FR-AUTH-004, FR-AUTH-005.
- **Related requirements:** FR-AUTH-010, FR-AUTH-011, FR-AUTH-012.

### FR-AUTH-010 - Session Security

- **Requirement:** The system shall protect authenticated sessions from exposure or unauthorized use.
- **Priority:** Must
- **Rationale:** Session credentials are bearer credentials and require secure transmission and browser storage controls.
- **Preconditions:** An authentication session is created.
- **Expected behaviour:** The proposed approach uses server-managed sessions with HTTP-only cookies. Session cookies must use secure production settings and appropriate SameSite settings. Production authentication endpoints must use HTTPS.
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

- **Requirement:** The system should allow an authenticated user to view basic account information, including registered email address and connected authentication providers.
- **Priority:** Should
- **Rationale:** Account visibility helps users review available login methods and linked identities.
- **Preconditions:** The user is authenticated and the account exists.
- **Expected behaviour:** The system returns account information only for the authenticated account.
- **Acceptance criteria:**
  - **Given** an authenticated user requests account information, **when** the account exists, **then** the system returns that user's registered email and connected providers.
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

### FR-AUTH-015 - Secure Password Storage

- **Requirement:** The system shall store passwords only using an approved dedicated password-hashing algorithm and shall never store plaintext passwords.
- **Priority:** Must
- **Rationale:** Passwords require dedicated, deliberately slow hashing to limit damage from database disclosure.
- **Preconditions:** A password-hashing algorithm and parameters are approved.
- **Expected behaviour:** Registration and credential changes produce a secure hash. Login uses the corresponding verification mechanism.
- **Acceptance criteria:**
  - **Given** a password is submitted during registration or change, **when** it is stored, **then** only a derived hash and approved algorithm parameters are persisted.
  - **Given** a password is verified, **when** verification occurs, **then** the submitted value is compared using the approved secure verification mechanism.
  - **Given** the database is inspected, **when** password fields are reviewed, **then** plaintext password values are absent.
- **Dependencies:** FR-AUTH-001, FR-AUTH-016.
- **Related requirements:** FR-AUTH-004.

### FR-AUTH-016 - Authentication Input Validation

- **Requirement:** The system shall validate registration and login input before processing authentication requests.
- **Priority:** Must
- **Rationale:** Input validation prevents malformed requests and policy violations from reaching account or provider workflows.
- **Preconditions:** Email format rules and password policy are configured.
- **Expected behaviour:** The backend rejects malformed or out-of-policy input and returns validation errors that expose no sensitive implementation detail.
- **Acceptance criteria:**
  - **Given** an email address has an unacceptable format, **when** registration or login is submitted, **then** the request is rejected.
  - **Given** a password violates the approved policy, **when** registration or password change is submitted, **then** the request is rejected.
  - **Given** malformed authentication input is submitted, **when** validation occurs, **then** the response does not disclose sensitive implementation details.
- **Dependencies:** Approved email format and password policy.
- **Related requirements:** FR-AUTH-001, FR-AUTH-015.

### FR-AUTH-017 - Basic Authentication Abuse Protection

- **Requirement:** The system shall apply configurable rate limiting to authentication endpoints to restrict repeated unauthorized attempts.
- **Priority:** Must
- **Rationale:** Basic abuse protection reduces credential-stuffing, brute-force, and endpoint automation risks.
- **Preconditions:** Rate-limit scope and thresholds are approved and configured.
- **Expected behaviour:** Repeated authentication requests exceeding the configured limit are restricted. Responses do not disclose whether an account exists.
- **Acceptance criteria:**
  - **Given** repeated requests exceed the approved authentication rate limit, **when** another request is submitted, **then** the system restricts the attempt.
  - **Given** authentication is rate-limited, **when** the response is returned, **then** it does not disclose account registration or password information.
  - **Given** a request is below the configured limit, **when** authentication is attempted, **then** normal validation occurs.
- **Dependencies:** Approved rate-limit thresholds and abuse-control infrastructure.
- **Related requirements:** FR-AUTH-004, FR-AUTH-016.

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
- **Dependencies:** FR-AUTH-001 through FR-AUTH-005; PostgreSQL tenant ownership metadata.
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
| Email/password authentication | Provides a non-OAuth path if approved | OAuth-only; external identity provider | Fewer registration options and more dependency on external providers | Requires password policy, secure hashing, abuse protection, and account recovery decisions |
| OAuth authentication | Uses established providers and avoids platform password custody for OAuth users | Email/password only; enterprise SSO | OAuth users lack the proposed provider options | Provider configuration, callback validation, and stable subject management add integration complexity |
| Explicit OAuth linking | Prevents account takeover through email matching | Automatic linking; no linking | Either weaker security or less account flexibility | Requires re-authentication or provider ownership verification and provider-identity uniqueness |
| HTTP-only server-managed sessions | Separates bearer credentials from frontend JavaScript and supports server-side invalidation | Signed JWTs; opaque tokens | Increased exposure or weaker revocation | Session storage, expiration, cookie configuration, and operational revocation add infrastructure cost |
| Tenant-derived server identity | Makes tenant ownership independent of request-supplied identifiers | Rely on client tenant IDs; per-request database lookup without server identity | Cross-tenant access risks | Requires consistent server-side context propagation across APIs and background operations |
| Role-based authorization | Separates regular-user and administrator capabilities | Single role; infrastructure-only administration | Unauthorized administrative access or missing operational control | Requires role assignment, permission checks, and audit integration |

Argon2id is a proposed password-hashing choice. Bcrypt is an acceptable alternative only if documented and justified during technical design. This document does not approve either algorithm.

Server-managed sessions with HTTP-only cookies are a proposed approach. Exact session storage, lifetime, and revocation behavior remain open technical-design decisions.

## 6. Open Decisions

| Decision | Current direction | Approval status |
|---|---|---|
| Email/password authentication | Included in attached draft | Proposed; conflicts with OAuth-only parent scope |
| Google OAuth | Supported in parent scope and attached draft | Draft; requires explicit approval |
| GitHub OAuth | Supported in parent scope and attached draft | Draft; requires explicit approval |
| Session management | Server-managed HTTP-only cookies | Proposed technical direction |
| Session storage | PostgreSQL or another approved store | Not decided |
| Session lifetime | Configurable | Exact duration not decided |
| Password-hashing algorithm | Argon2id preferred; bcrypt alternative | Not approved |
| Password policy | Minimum length and composition | Not decided |
| OAuth provider scopes | Minimum required scopes | Not decided |
| Authentication rate-limit thresholds | Configurable | Not decided |
| Account deletion cleanup | Coordinate with document and tenant lifecycle | Not decided |

## 7. Assumptions

- The attached file is the latest detailed draft for authentication and user management.
- The earlier parent scope remains the source of truth for approved decisions only.
- The attached document's status means its requirements are proposed, not approved.
- Email/password authentication is not introduced as an approved parent-scope decision by this document.
- OAuth account linking is performed only after explicit provider ownership verification.
- Frontend controls do not replace backend authorization.

## 8. Related Documents and Dependencies

- `docs/requirements/system-requirements.md` - parent scope and architecture baseline.
- `docs/requirements/product-scope-and-user-roles.md` - scope and role baseline.
- `docs/requirements/functional-requirements/guest-workspaces.md` - guest authentication and temporary workspace behavior.
- `docs/requirements/functional-requirements/document-management.md` - account and document deletion dependencies.
- `docs/requirements/non-functional-requirements/security-and-privacy.md` - session, password, authorization, and privacy controls.
- `docs/requirements/acceptance/acceptance-criteria.md` - cross-document authentication acceptance scenarios.
- `docs/requirements/acceptance/requirements-traceability-matrix.md` - requirement-to-test traceability.

Architecture documents for authentication, authorization, database design, API/session management, and data deletion must be reviewed before technical design or approval.

## 9. Conflicts

The attached authentication draft conflicts with the earlier parent scope at one material point: it introduces Email/Password registration and login while the earlier parent scope explicitly names Google and GitHub OAuth for registered users and does not approve email/password authentication.

This document does not resolve the conflict. Email/password requirements are marked proposed. Explicit approval is required before changing the parent scope or implementation baseline.
