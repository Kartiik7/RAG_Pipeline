# PHASE 4 PROMPT: Frontend Shell and Authentication UI

You are the implementation agent for the RAG Document Intelligence Platform. You are implementing **Phase 4 only**. Do not start, prepare or stub later phases.

## 0. Working rules

1. **Read first.** Read `AGENTS.md`, `docs/development.md`, `docs/authentication.md`, system-architecture sections 1, 3, 8 and 10, and ADRs 0009, 0010, 0013 and 0016. Accepted ADRs are binding.
2. **Stop and ask me** before: adding a dependency not listed in section 3, changing anything outside this phase, needing any backend change, or resolving a conflict with the architecture documents.
3. **Before writing code**, post a short plan. If you have no blocking question, continue.
4. **Secrets.** The frontend contains none. Never print, log or commit credentials. Never ask me to paste secrets or cookie values into chat.
5. **Git.** Confirm Phase 3 is merged into `main` (check that `docs/authentication.md` and migration `0002` are on `main`) and that `main` is current; if not, stop and ask. Create `phase-04-frontend-shell` from `main`. Small commits. Do not push, open pull requests, change git configuration or rewrite history.
6. **Honest reporting.** Report only what you ran. Anything not run is "not run", with the reason.
7. **No speculative work.** No pages, components, state or API calls for later phases.

## 1. Existing state

A FastAPI backend under `/api` with these authentication endpoints (see `docs/authentication.md`): `GET /api/auth/session` (always 200; anonymous or authenticated body with `providers`, `guest_enabled`, and for authenticated users `user.kind`, `user.display_name`, `workspace.kind`, `workspace.name`, `csrf_token`, `session_expires_at`), `POST /api/auth/guest` (201, same body, sets the session cookie), `GET /api/auth/{google|github}/login` (redirect to the provider), callbacks that redirect to `/` or `/?auth_error=<code>`, and `POST /api/auth/logout` (204, needs the `X-CSRF-Token` header). Errors use `{"error": {"code","message","request_id"}}`; codes include `unauthorized`, `forbidden`, `csrf_failed`, `rate_limited` (with `Retry-After`), `quota_exceeded`, `service_unavailable`. The session cookie is `HttpOnly`. Unsafe requests are checked against `PUBLIC_BASE_URL` via `Origin`. The architecture serves the built frontend and the API from **one origin** through Caddy (Phase 15).

## 2. Objective

Create the React and TypeScript single-page application shell: project tooling, a typed API client, session handling, sign-in and guest entry, an authenticated shell with sign-out, careful handling of every auth error state, accessibility, tests, CI, and documentation. It must work in local development through a same-origin dev proxy and produce a static build that Caddy can serve later.

**Expected outcome:** I can open the app, sign in with Google or GitHub or continue as a guest, see who I am, sign out, and see sensible messages for every failure, with no token ever readable by JavaScript.

## 3. Fixed choices (approved; do not reopen)

| Area | Choice |
| --- | --- |
| Stack | React, TypeScript (strict), Vite, React Router. Plain CSS with CSS variables. **No UI component library, no CSS framework, no state-management library, no data-fetching library, no schema-validation library, no icon or font packages** |
| Package manager | npm, committed `package-lock.json`, Node at the current Active LTS recorded in `.nvmrc` and `engines` (check the official release schedule and cite it) |
| Quality tools (dev only) | ESLint with typescript-eslint and the react-hooks plugin, Prettier, Vitest, React Testing Library with user-event and jest-dom, jsdom, `axe-core` |
| Project folder | `frontend/` at the repository root |
| Dev origin | `http://localhost:5173` (Vite, `strictPort: true`), proxying `/api` to `http://127.0.0.1:8000` **without** changing the origin header or host, so cookies and the origin check behave as in production |
| Language | English only |
| Fonts | System font stack. No third-party fonts, scripts, analytics or CDNs |

**Supply-chain rules for npm** (stricter than Python because of recent ecosystem attacks): pin exact versions (no `^` or `~`); every package, including transitive ones added by your installs, should have been published at least 14 days before you add it, verified with `npm view <pkg> time`, and reported; CI and local clean installs use `npm ci --ignore-scripts`; report any package that needs an install script and stop and ask. Keep the direct dependency list to what section 3 names. Report every direct dependency with version, release date, licence and purpose.

Add **ADR 0017, "Frontend stack"** (Accepted) and its index row. Touch no other architecture document.

## 4. Scope and implementation sequence

Commit after each step.

### 4.1 Project setup
Vite React TypeScript template adapted to the rules above, with: strict TypeScript (`noUncheckedIndexedAccess`, no implicit any), ESLint and Prettier configured and enforced, Vitest configured, scripts `dev`, `build`, `preview`, `lint`, `format:check`, `typecheck`, `test`. Absolute base path `/` so assets load under client-side routes. No environment variables are required or allowed to carry secrets.

Dev server: port 5173, `strictPort`, proxy `/api` to `http://127.0.0.1:8000` with the original `Host` and `Origin` preserved. Preview server: serve the build with the proposed security headers from section 6 so you can verify the production build under them.

### 4.2 API client (`src/api`)
- A small `fetch` wrapper: same-origin credentials, JSON in and out, request timeout of 15 seconds with `AbortController`, and no retry of unsafe requests.
- Parse the error envelope into an `ApiError` carrying status, code, message, request ID and `Retry-After` seconds. Non-envelope failures (network down, proxy error, non-JSON body) become a distinct error kind, never a crash.
- Typed functions for the auth endpoints. **Validate the shape of every response at runtime** with small hand-written type guards (no validation library); an unexpected shape becomes a clear "unexpected response" error.
- The CSRF token is held **in memory only** (React state). Never write it, the session, or any personal data to `localStorage`, `sessionStorage`, IndexedDB, cookies from JavaScript, or the URL.

### 4.3 Session handling (`src/auth`)
A provider and hook exposing `status` (`loading`, `anonymous`, `authenticated`, `error`), the session data, and `refresh`, `startGuest`, `logout`. Behaviour:
- Load the session once on start; show a neutral loading state with no flash of the signed-out page for returning users.
- Backend unreachable or erroring: show a clear error state with a retry action and the request ID when present.
- On `session_expires_at`, schedule a refetch (safe against very long timeouts) and show a "session expired" message when the session ends.
- On 401 from any call: treat as signed out. On `csrf_failed`: refetch the session and show an error; do not auto-retry unsafe requests.
- On 429: show the wait time from `Retry-After`; on `quota_exceeded`: show a plain message.
- Sign-in is a **top-level navigation** to `/api/auth/{provider}/login` using ordinary links, not `fetch`.
- Read `?auth_error=` once, map known codes to fixed human messages (unknown codes get a generic one), then remove the parameter from the address bar with `history.replaceState`. Never render the raw parameter.

### 4.4 Pages and components
Keep the surface small:
- **Landing (signed out):** product name constant, a short plain explanation (ask questions about your own PDFs and get answers with page citations), buttons only for the providers the session response enables, a "Continue as guest" button when guests are enabled, and a notice component (below). If no method is available, show an explanatory message.
- **Notice component** with the facts from the architecture: version 1 handles English, text-based PDFs only; every question is answered on its own, with no conversation memory; this is a free-tier demo; **content sent for answering may be processed by an external AI provider that can use it to improve its products, so users must not upload confidential material**; guest data is deleted after a short time. Keep all such text in one file so it can be edited later. Do not hard-code numeric limits that the backend owns.
- **Signed-in shell:** header with product name, display name (rendered strictly as text), a "Guest" or account indicator, session expiry for guests with a plain countdown or time, and a sign-out button. A main area stating who is signed in and which workspace is active. **No placeholders for documents, upload or chat.** Later phases add them.
- **Guest banner:** visible to guests, explains temporary data and when it ends.
- **404 page** and a catch-all route. Routing uses React Router; the app must work when a deep link is opened directly (document the SPA fallback Caddy will need).
- Product name: one exported constant (`APP_NAME`, default "Document Intelligence Platform") so it can be changed in one place.

### 4.5 Accessibility and responsiveness
Semantic landmarks, one `h1` per page, labelled controls, visible focus, full keyboard operation, correct `aria-live` announcements for loading, errors and session changes, focus moved sensibly after navigation and sign-out, sufficient contrast, support for `prefers-color-scheme` and `prefers-reduced-motion`, layouts that work from 320 px wide upward. No automatic redirects or timeouts that trap a user without notice.

### 4.6 Continuous integration
Add a `frontend` job (existing jobs unchanged): checkout and `actions/setup-node` pinned to full commit SHAs with the version in a comment, Node version from `.nvmrc`, `npm ci --ignore-scripts`, lint, format check, typecheck, tests, build, and an informational `npm audit --omit=dev` (do not fail the build on it, but publish the output in the job summary). Minimal permissions, a timeout, caching only of the npm download cache, no secrets.

### 4.7 Documentation
- `docs/frontend.md`: structure, commands, the dev proxy and why it preserves the origin, how to point OAuth for local development at `http://localhost:5173` (set `PUBLIC_BASE_URL`, provider redirect URIs `http://localhost:5173/api/auth/<provider>/callback`, restart the API), security rules for frontend code (below), the proposed production security headers (section 6) and the SPA fallback Caddy must provide, how to add a page, and a **manual verification checklist** for me (sign in with each provider, guest, expiry, sign-out, errors, keyboard-only pass, narrow-screen pass).
- Update `README.md`, `docs/development.md`, `AGENTS.md` (frontend rules), `.env.example` (note the dev origin) and `docs/authentication.md` (dev-origin note).

## 5. Testing requirements

Vitest with fetch mocked at the module boundary (no real network). No test may need the backend.

| Area | Tests |
| --- | --- |
| API client | Envelope parsing; network failure, non-JSON body and timeout become distinct error kinds; `Retry-After` parsed; responses with unexpected shape rejected; unsafe requests are never retried |
| Session | Loading state without a signed-out flash; anonymous, authenticated and error states; refetch at expiry; 401 handling; `csrf_failed` refetch without auto-retry |
| Landing | Only enabled providers shown; exact login `href`s; guest button hidden when disabled; no-method message; guest start posts once, shows the signed-in shell, and handles `rate_limited` with the wait time |
| Auth errors | Known and unknown `auth_error` values map to fixed text; the raw value is never rendered; the parameter is removed from the URL |
| Signed-in shell | Display name and workspace name appear **as text**: a name such as `<img src=x onerror=alert(1)>` renders literally and creates no element; guest banner only for guests; sign-out sends `X-CSRF-Token` from memory, clears state and shows the landing page |
| Storage | A spy proves nothing is written to `localStorage`, `sessionStorage` or `document.cookie` during any flow |
| Routing | Deep link to an unknown path shows the 404 page; direct load of `/` works |
| Accessibility | `axe-core` reports no violations for landing, error, loading and signed-in states; keyboard-only operation of the main flows |

Also run and report: lint, format check, typecheck, full tests, the production build with its size (report gzip size of the JS bundle), and a manual check of the production build under the preview server's security headers with no console CSP violations.

## 6. Security requirements

- No token, CSRF value or personal data in browser storage or the URL.
- Render all server-provided strings as text. `dangerouslySetInnerHTML`, `innerHTML`, `eval` and `new Function` are forbidden; enforce with ESLint rules.
- No third-party origins at run time.
- The build must work under this proposed production policy (verify under `vite preview` and document it for Phase 15): `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'`, plus `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin` and a restrictive `Permissions-Policy`. Note in the docs that the PDF viewer in Phase 12 will need a reviewed relaxation.
- Dependencies pinned, lockfile committed, install scripts disabled.
- Error messages shown to users are fixed strings plus the request ID; never raw server text.

## 7. Explicitly out of scope

Any backend change (stop and ask if you think one is needed); document upload, list, status, chat or citation UI; PDF viewer; quota or limit displays; admin pages; internationalisation; analytics; service workers or PWA features; end-to-end browser tests (Phase 14); a frontend Docker image or Caddy configuration (Phase 15); state or UI libraries; changes to architecture documents other than ADR 0017 and its index row.

## 8. Acceptance criteria (Definition of Done)

- [ ] `npm ci --ignore-scripts`, lint, format check, typecheck, all tests and the production build pass from a clean clone.
- [ ] Every row of section 5 maps to named tests (provide the mapping); no row without a test unless you say so.
- [ ] The production build runs under the proposed security headers with no CSP violations.
- [ ] No browser storage use; no `dangerouslySetInnerHTML`; no third-party requests (verify from the built output and the network log in the preview run).
- [ ] The dev proxy works: with the API running, the app loads at `http://localhost:5173` and `GET /api/auth/session` returns through the proxy (I will perform the real sign-in checks myself).
- [ ] CI workflow updated; existing jobs unchanged; no secrets.
- [ ] `docs/frontend.md` (with the manual checklist), other docs and ADR 0017 updated.
- [ ] No dependency outside section 3; nothing implemented from section 7.

## 9. Final report (required format)

1. Summary in five lines or fewer.
2. Files created or modified.
3. Dependencies: version, release date, licence, purpose, 14-day rule; Node version and the schedule page cited.
4. Test mapping (section 5 row to test names) with coverage gaps flagged honestly.
5. Commands run and results for each acceptance item, including bundle size.
6. Deviations, assumptions, and anything not verified (including what I must verify in a real browser).
7. Security checks performed and residual risks.
8. Backend or architecture issues discovered (do not fix them).
9. Open questions for later phases.
10. What Phase 5 will need from me.

Then stop. Do not begin Phase 5.
