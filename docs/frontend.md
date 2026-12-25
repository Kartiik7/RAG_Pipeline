# Frontend (Phase 4)

The React and TypeScript application lives in `frontend/`. It provides sign-in, guest entry, session display, sign-out, and the authentication notices. Document and chat views are outside this phase.

## Local development

Use Node.js 26.15.1 and npm. Node 26 is Active LTS in the [official Node.js release schedule](https://nodejs.org/en/about/previous-releases). From the repository root:

```powershell
Set-Location frontend
npm ci --ignore-scripts
npm run dev
```

Vite serves `http://localhost:5173` and proxies `/api` to `http://127.0.0.1:8000`. The proxy keeps the incoming `Host` and `Origin`; the API validates the browser origin and sets same-origin cookies. Set `PUBLIC_BASE_URL=http://localhost:5173` in the root `.env`, register `http://localhost:5173/api/auth/google/callback` and/or `http://localhost:5173/api/auth/github/callback` with the OAuth providers, and restart the API.

Commands: `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm test`, and `npm run build`. `npm run preview` serves the static build on port 4173 with the proposed headers below.

## Security

Session and CSRF data stay in memory. Frontend code must not use browser storage, read/write the session cookie, put tokens or personal data in URLs, or render server strings as HTML. Errors shown to users are fixed text; request IDs may be shown for support. All API calls use same-origin credentials. Do not add third-party runtime requests, fonts, scripts, analytics, or dependencies outside the approved stack.

The production policy proposed for Phase 15 is:

```text
default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'
```

Also send `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and a restrictive `Permissions-Policy`. The Phase 12 PDF viewer will need a reviewed CSP relaxation. Caddy must serve the built files and fall back to `/index.html` for client-side routes.

## Adding a page

Add a React Router route in `src/App.tsx`, keep the page within the Phase 4 authentication scope, use semantic landmarks and a single page `h1`, and add tests for loading, error, and keyboard behavior where applicable. Keep display text and privacy notices in `src/content.ts` when they are shared or policy-sensitive.

## Manual browser checklist

- [ ] Sign in with each configured provider and return to the app.
- [ ] Continue as guest, check the guest label and expiry, then sign out.
- [ ] Check disabled providers, rate limit, unavailable API, CSRF failure and callback error messages.
- [ ] Complete the main flow with keyboard only and inspect focus movement.
- [ ] Check the layout at 320 px wide and under light and dark system themes.
- [ ] In preview, inspect response headers, console for CSP violations, and network requests for third-party origins.
- [ ] With the API running, verify `GET /api/auth/session` succeeds through the Vite proxy at `http://localhost:5173`.
