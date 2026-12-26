# ADR 0017: Frontend stack

**Status:** Accepted  
**Date:** 2026-12-24

## Context

Phase 4 needs a small same-origin authentication interface that can be served as static files by the later Caddy deployment. It must keep the HttpOnly session cookie inaccessible to JavaScript and avoid adding runtime services.

## Decision

Use React, strict TypeScript, Vite, React Router, and plain CSS with CSS variables. Use npm with exact dependency versions and a committed lockfile. The runtime is Node.js 26 Active LTS. Keep session and CSRF state in memory, use same-origin API requests, and build static assets under `/` for the later Caddy SPA fallback. Use Vitest, React Testing Library, axe-core, ESLint and Prettier for development quality checks.

## Consequences

The frontend is a same-origin static application with no UI, state, data-fetching, schema-validation, icon, font, or CSS framework dependency. Production hosting must supply the documented security headers and SPA fallback. PDF display may require a separately reviewed CSP change in Phase 12.
