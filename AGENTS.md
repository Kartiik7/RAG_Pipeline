# Working Rules

- Implement only the active phase; stop before later phases.
- Read the system architecture and all ADRs before changing code.
- Accepted ADRs are binding. Propose a new ADR and stop if a change is needed.
- Provisional embedding, reranking, and fusion decisions stay configurable.
- Ask before adding an unlisted dependency or service, requesting credentials, or changing scope.
- Pin dependencies and prefer releases at least 14 days old; record exceptions.
- Tenant-owned data must receive row-level security in the migration that creates it.
- Tenant-owned tables have a `tenant_id` column and must receive `ENABLE` and `FORCE ROW LEVEL SECURITY`, explicit policies, and least-privilege grants in their creation migration.
- `workspaces` is the separate tenant-root category: it has no `tenant_id`, has forced RLS, and is not an identity exception.
- Identity-exception tables have no `tenant_id` and must be listed in the explicit `IDENTITY_EXCEPTION_TABLES` allowlist guarded by database tests.
- Every application table must be classified as tenant-owned, tenant root, or identity exception. Database guards must reject unclassified tables and verify forced RLS on tenant-root tables.
- Keep all API routes under `/api`.
- Use pure ASGI middleware for request context and streaming compatibility.
- Never log query strings, headers, cookies, or request/response bodies.
- Never commit secrets; use placeholders in `.env.example`.
- Do not push commits or open pull requests.
- Frontend code must keep session, CSRF and personal data in memory only; never use browser storage or render server strings as HTML.
- Keep frontend requests same-origin and do not add third-party runtime origins, scripts, fonts, analytics, or packages outside the active phase's approved list.
