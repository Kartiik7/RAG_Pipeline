# Working Rules

- Implement only the active phase; stop before later phases.
- Read the system architecture and all ADRs before changing code.
- Accepted ADRs are binding. Propose a new ADR and stop if a change is needed.
- Provisional embedding, reranking, and fusion decisions stay configurable.
- Ask before adding an unlisted dependency or service, requesting credentials, or changing scope.
- Pin dependencies and prefer releases at least 14 days old; record exceptions.
- Tenant-owned data must receive row-level security in the migration that creates it.
- Any table with a `tenant_id` column must have `ENABLE` and `FORCE ROW LEVEL SECURITY`, explicit policies, and least-privilege grants in the same migration that creates it.
- Every app table without `tenant_id` must have an explicit guard classification as an identity exception or tenant root. `workspaces` is a tenant root and has forced RLS; do not classify it as an identity exception.
- Every application table without a `tenant_id` column must be in the explicit identity-exception allowlist guarded by the database tests.
- Keep all API routes under `/api`.
- Use pure ASGI middleware for request context and streaming compatibility.
- Never log query strings, headers, cookies, or request/response bodies.
- Never commit secrets; use placeholders in `.env.example`.
- Do not push commits or open pull requests.
