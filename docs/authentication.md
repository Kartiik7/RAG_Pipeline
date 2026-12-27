# Authentication and Sessions (Phase 3)

The API supports Google and GitHub authorization-code sign-in with PKCE S256, plus temporary guest sessions. It stores provider name, provider subject and a sanitized public display name; it never requests email or persists provider access tokens. OAuth state and a short-lived browser-binding cookie prevent login CSRF and replay. Callback failures redirect to `/?auth_error=authentication_failed` without copying provider text into the URL.

## Session and CSRF behaviour

The browser receives a random opaque session token in an `HttpOnly`, `SameSite=Lax`, `Path=/` cookie. The database stores only its SHA-256 hash. Cookies are `Secure` outside `ENVIRONMENT=local`; secure cookie names use the `__Host-` prefix. Registered sessions expire after 14 days absolute or 3 days idle; guest sessions expire after 24 hours. Registered session activity is written at most once per five minutes. Authentication responses use `Cache-Control: no-store`.

Unsafe requests must have an `Origin` or `Referer` matching `PUBLIC_BASE_URL`; a present `Sec-Fetch-Site` must be `same-origin` or `none`. Authenticated unsafe requests also send `X-CSRF-Token` matching the token returned by `/api/auth/session` (constant-time comparison). Logout is idempotent, requires origin validation, and checks CSRF when the session is valid.

`get_principal` resolves the server-side identity and workspace membership. `resolve_tenant(principal, "own")` returns that principal's own workspace. `resolve_tenant(principal, "demo")` returns the workspace with kind `demo` and marks it read-only; writes are rejected. No endpoint accepts a tenant ID from a client.

## Limits and cleanup

The coarse API limit is 300 requests/minute/IP, excluding `/api/livez`; auth endpoints allow 20/minute/IP. Guest creation is limited to 5/hour and 20/day/IP, plus 500/day globally using an atomic PostgreSQL quota counter. IP limits are in process and bounded in memory. Forwarded IP addresses are considered only when the immediate peer matches `TRUSTED_PROXY_CIDRS`. IP addresses are not written to PostgreSQL. Settings for guest uploads and questions are reserved for enforcement by later phases; no upload or question routes exist yet.

`purge_expired(engine, now, batch_size)` deletes expired sessions and OAuth flows, quota rows older than seven days, and expired guest users with their workspaces. It is implemented for the future worker but is not scheduled in this phase. Later tenant tables must cascade from `workspaces`; later phases clean associated files and index entries.

To create the empty shared demo workspace locally as `rag_app`, set `DATABASE_URL` in the root `.env` (the script also reads `.env.local` overrides) and run `uv run --project backend python scripts/seed_demo_workspace.py` from the repository root. The fixed workspace UUID is `f2f087d5-3460-45dd-a1fd-04f6d8da12a2`; the script adds no documents.

Signing in while a guest session is present issues a new registered session and leaves the guest workspace to expire; guest data is not linked or transferred.

## Accepted implementation deviations

- OAuth success and failure redirects use HTTP 303. This makes the browser follow the callback with a GET after the provider returns by GET; callback database outages use the same status and the explicit `service_unavailable` error marker.
- `compose.yaml` passes `DATABASE_URL` through the Compose environment interpolation, so Compose requires it at startup. This keeps the container on the configured application role and avoids embedding a development database URL in the compose file; set it in the untracked `.env` or process environment before `docker compose up`.
- `workspaces` is classified as a tenant root, a distinct category from both tenant-owned rows and identity exceptions. It has no `tenant_id`; forced RLS uses transaction context to expose only the current workspace or the read-only demo workspace.
- Session resolution checks that the session owner still has a workspace membership before authenticating the request. This adds a membership lookup so a valid token alone cannot restore access after membership removal.
- Guest and OAuth cleanup is exposed as a purge function but is not scheduled in Phase 3. A worker will schedule it in a later phase.

## Local OAuth setup

Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GITHUB_CLIENT_ID`, and `GITHUB_CLIENT_SECRET` in the untracked root `.env`. A provider with either value missing is disabled. Configure these exact callback URLs in the provider application:

- Google: `http://localhost:8000/api/auth/google/callback`
- GitHub: `http://localhost:8000/api/auth/github/callback`

For a different browser origin, set `PUBLIC_BASE_URL` and register the same origin with the callback suffix. Google requests `openid profile`; GitHub requests no additional scopes. Production requires HTTPS and at least one configured provider.

Frontend development uses `http://localhost:5173`. Set `PUBLIC_BASE_URL=http://localhost:5173`, register `http://localhost:5173/api/auth/google/callback` and/or `http://localhost:5173/api/auth/github/callback`, and restart the API. Vite proxies `/api` while preserving the origin.

## Browser verification checklist (manual; not run here)

1. Start PostgreSQL and apply migrations with the local owner URL: `uv run --project backend alembic upgrade head`.
2. Start the API from `backend`: `uv run uvicorn --factory --app-dir src rag_platform.main:create_default_app --host 127.0.0.1 --port 8000 --no-access-log --loop asyncio:SelectorEventLoop`.
3. Open `http://localhost:8000/api/auth/session`; expect `authenticated: false`, enabled provider names and `guest_enabled: true`.
4. Open `http://localhost:8000/api/auth/google/login` or `/api/auth/github/login`, complete provider consent, and expect to return to `/` with a session cookie.
5. Open `/api/auth/session`; verify authenticated user/workspace metadata, a CSRF token, and an expiry. The cookie value must not appear in JSON.
6. Send `POST /api/auth/logout` from the same origin with the cookie and `X-CSRF-Token`; verify the cookie is cleared and `/api/auth/session` returns unauthenticated.
7. Repeat the flow with guest creation (`POST /api/auth/guest`) and confirm the 24-hour expiry and CSRF response.
