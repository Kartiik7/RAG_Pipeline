# Database foundation

PostgreSQL is the source of truth. SQLAlchemy Core is used for API connections; migrations are hand-written Alembic SQL and use a direct owner connection.

## Tables

| Table | Columns | Constraints and access |
| --- | --- | --- |
| `users` | `id uuid`, `kind`, `display_name`, `created_at`, `expires_at` | `pk_users`, `ck_users_kind`, `ck_users_expiry`; identity exception, app SELECT/INSERT/UPDATE |
| `identities` | `id uuid`, `user_id uuid`, `provider`, `subject`, `created_at` | `pk_identities`, `fk_identities_user_id_users` (cascade), `ck_identities_provider`, `uq_identities_provider_subject`, `ix_identities_user_id`; no app DELETE |
| `workspaces` | `id uuid`, `kind`, `name`, `created_at`, `expires_at` | `pk_workspaces`, `ck_workspaces_kind`, `ck_workspaces_expiry`; forced RLS |
| `memberships` | `id uuid`, `tenant_id uuid`, `user_id uuid`, `role`, `created_at` | `pk_memberships`, named cascading foreign keys, `ck_memberships_role`, `uq_memberships_tenant_user`, `ix_memberships_user_id`; forced RLS |
| `sessions` | `id uuid`, `user_id uuid`, `token_hash bytea`, `csrf_token`, `created_at`, `last_seen_at`, `expires_at` | unique token hash, cascading user FK, user and expiry indexes; identity exception |
| `auth_flows` | `id uuid`, binding and state hashes, PKCE verifier, provider, timestamps | unique hashes, provider check, expiry index; identity exception |
| `quota_usage` | `subject`, `quota_name`, `window_start`, `count` | composite primary key, nonnegative count; identity exception |
| `jobs` | `id`, `tenant_id`, `type`, `payload`, status/attempt fields, lease/heartbeat fields, fixed error kind/code, dedupe key, request ID, lifecycle timestamps | tenant-owned, forced RLS; `rag_app` inserts/selects its tenant; `rag_worker` has the only cross-tenant queue policy and restricted scheduling updates |
| `documents` | `id`, `tenant_id`, title, creator, timestamps, soft-delete timestamp, active version | tenant-owned, forced RLS; app and worker are transaction-tenant scoped |
| `document_versions` | `id`, `tenant_id`, document, version number, status (`pending`, `processing`, `chunked`, `ready`, `failed`, `superseded`), fixed failure code, size, SHA-256, storage key, parser/chunker metadata, embedding model/revision/dimension, collection name, indexed time, timestamps | tenant-owned, forced RLS; tenant/hash index; writes reject demo workspace |
| `stored_blobs` | `storage_key`, nullable `version_id`, size, registration time | identity exception: global object registry required for orphan cleanup without cross-tenant reads; app inserts and links only, worker selects and deletes |

UUID primary keys default to `gen_random_uuid()`; timestamps use `timestamptz`. No email is stored. Workspaces are tenants; the `tenant_id` column references `workspaces(id)`.

## Roles and context

- The database owner provisions roles and owns schema objects. It is never used by the API.
- `rag_app` is the API role and has no superuser, role-creation, database-creation, replication or RLS-bypass privilege. It owns no objects.
- `rag_worker` is provisioned with the same restricted attributes; migration `0003` adds only the queue and scheduled-purge privileges described below.
- Migration `0003` grants `rag_worker` cross-tenant `SELECT` and limited `UPDATE` on `jobs` only. Workspace and membership policies retain their existing tenant/user predicates for the worker's scheduled purge; identity-table privileges are limited to the columns and deletes needed by `purge_expired`.
- `system_transaction()` is for identity lookups. `user_transaction(user_id)` can read only the caller's memberships and corresponding workspaces. `tenant_transaction(tenant_id, user_id)` sets a required UUID tenant context.
- Tenant and user settings use transaction-local `set_config(..., true)`. No session-level `SET` is used. The role guard rejects superusers and `BYPASSRLS` outside tests.
- RLS is enabled and forced for `workspaces` and `memberships`. `workspaces` is separately classified as the tenant root; its select policy exposes the shared `demo` workspace for read access while its write policies remain tenant-scoped. `users`, `identities`, `sessions`, `auth_flows` and `quota_usage` form the explicit identity exception and have least-privilege grants to `rag_app`.

## Required rule for later migrations

Classify every application table in one of three categories:

1. **Tenant-owned:** has `tenant_id`; the creation migration must enable and force RLS, define explicit per-command policies, and grant least privilege. Policies must fail closed without transaction context.
2. **Tenant root:** `workspaces`; has no `tenant_id`, but must have enabled and forced RLS, explicit policies, and least-privilege grants. It is not in the identity allowlist.
3. **Identity exception:** has no `tenant_id` and is listed in `IDENTITY_EXCEPTION_TABLES` (`users`, `identities`, `sessions`, `auth_flows`, `quota_usage`, `stored_blobs`). `stored_blobs` is global because reconciliation must compare registered object keys with bucket listings without granting worker cross-tenant reads of document rows.

Database tests reject unclassified tables, verify forced RLS for tenant-owned and tenant-root tables, and include meta-tests for unprotected and unclassified tables. **Every write policy on tenant-owned tables must include a check that the row's workspace kind is not `demo`**, for both `USING` and `WITH CHECK` where applicable. Reads from demo remain available; this prevents a missed API authorization check from changing shared demo content. Seeding the demo corpus in Phase 16 needs its own separately reviewed privileged path. Later tenant tables must cascade from `workspaces`; later phases clean related files and index entries.

The reusable form for an `INSERT` policy is:

```sql
CREATE POLICY <table>_insert ON <table> FOR INSERT TO rag_app
WITH CHECK (
    tenant_id = current_tenant_id()
    AND EXISTS (
        SELECT 1 FROM workspaces w
        WHERE w.id = tenant_id AND w.kind <> 'demo'
    )
);
```

For `UPDATE`, put the same predicate in both `USING` and `WITH CHECK`; for `DELETE`, use it in `USING`. A tenant-scoped `SELECT` policy may remain readable for demo rows.

## Migration 0004 grants

| Table | `rag_app` | `rag_worker` | RLS |
|---|---|---|---|
| `documents` | `SELECT, INSERT, UPDATE, DELETE` | `SELECT, DELETE` | enabled and forced; tenant context; write policies reject demo |
| `document_versions` | `SELECT, INSERT, UPDATE, DELETE` | `SELECT, DELETE` | enabled and forced; tenant context; write policies reject demo |
| `stored_blobs` | `SELECT, INSERT`, `UPDATE(version_id)` | `SELECT, DELETE` | global identity-exception registry; no tenant data read policy |

## Migration 0006 indexing grants

Migration `0006` records embedding and collection metadata on `document_versions` and adds the `superseded` status plus the fixed indexing failure codes. It keeps `rag_app`'s pre-existing version-column update surface, but explicitly revokes the table-level update grant before granting those old columns individually; the new embedding columns are not writable by `rag_app`.

| Table | `rag_app` | `rag_worker` | RLS and policy |
|---|---|---|---|
| `document_versions` | Existing select/insert/delete and update of pre-0006 columns only | Existing select/delete; update of `status`, `failure_code`, `parser_name`, `parser_version`, `parser_profile`, `chunker_version`, `chunker_config`, `page_count`, `chunk_count`, `processed_at`, `updated_at`, and the five new embedding/collection columns | forced tenant RLS; worker updates require tenant context and reject demo |
| `documents` | Existing select/insert/update/delete | Existing select/delete; update of `active_version_id` and `updated_at` only | forced tenant RLS; worker update requires tenant context and rejects demo |
| `chunks` | `SELECT` | `SELECT, INSERT, DELETE` | forced tenant RLS; `chunks_select` requires current tenant; `chunks_insert` and `chunks_delete` require current tenant and reject demo |

No `rag_app` grant is added for indexing metadata. The worker's cross-tenant policy set remains exactly `{jobs}`; indexing and publication use `tenant_transaction(tenant_id)`.

The publishing transaction marks the new version `ready`, stores its embedding metadata, updates `documents.active_version_id`, and marks its prior active version `superseded`. All of this happens under the current tenant. The worker deletes chunks for retired versions under the same tenant context. Qdrant is not part of the PostgreSQL transaction; the active-version pointer is the final read gate.

## Background jobs (Phase 5)

`jobs` is tenant-owned. The API creates rows through `tenant_transaction` in the same transaction as the operation that requires the work. The worker's cross-tenant policy is deliberately limited to queue claim and scheduling; it must use `tenant_transaction(job.tenant_id)` for tenant data. The exact-set guard requires the cross-tenant worker policy table set to `{jobs}`. See [`docs/worker.md`](worker.md) for lease, retry, and runtime details.

## Local provisioning and migration

The local Compose stack and CI use PostgreSQL 18.7 (`postgres:18.7-bookworm`, pinned by digest). The official PostgreSQL 18 image uses `PGDATA=/var/lib/postgresql/18/docker`; mount the persistent volume at `/var/lib/postgresql`, not `/var/lib/postgresql/data`.

When moving the local Compose stack from PostgreSQL 17 to 18, run `docker compose down` (without `-v`) and recreate the stack. PostgreSQL 18 uses a new `postgres18_data` volume, leaving the old PostgreSQL 17 volume untouched. Provision the database roles, run migrations, and rerun the database tests.

The old PostgreSQL 17 volume can be deleted manually once its data is no longer needed. First run `docker volume ls` to identify its exact name, then use `docker volume rm [exact_old_volume_name]`. Do not use `docker compose down -v`, as it also deletes the Qdrant volume.

1. Copy `.env.example` to `.env` and set local random values. Set `DATABASE_ADMIN_URL` to the Compose owner directly and `DATABASE_URL` to `rag_app` on `127.0.0.1:5432`. Keep both out of chat and version control.
2. Start PostgreSQL with `docker compose up -d postgres`.
3. In PowerShell at the repository root, load only the database settings into the current process without printing them:

   ```powershell
   $localSettings = @{}
   Get-Content .env | ForEach-Object {
       if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
           $localSettings[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'")
       }
   }
   foreach ($name in @('DATABASE_ADMIN_URL', 'DATABASE_URL', 'RAG_APP_PASSWORD', 'RAG_WORKER_PASSWORD')) {
       [Environment]::SetEnvironmentVariable($name, $localSettings[$name], 'Process')
   }
   ```

4. From the repository root, run `python scripts/provision_roles.py`. The script rotates both role passwords and reports role attributes without printing passwords. Make sure `DATABASE_URL` contains the same app password as `RAG_APP_PASSWORD`; use a URL-safe password or percent-encode special characters in the URL. You can check the match without displaying either value:

   ```powershell
   uv run --project backend python -c "import os; from sqlalchemy.engine import make_url; print(make_url(os.environ['DATABASE_URL']).password == os.environ['RAG_APP_PASSWORD'])"
   ```

   This must print `True` before running the tests.
5. From `backend`, run `uv run alembic upgrade head` (admin URL). To require database tests instead of allowing skips, run:

   ```powershell
   $env:REQUIRE_DB_TESTS = '1'
   uv run pytest -m db -rs -p no:cacheprovider
   ```

6. Migration reversibility can be checked with `uv run alembic downgrade base` then `uv run alembic upgrade head`.

Alembic reads only `DATABASE_ADMIN_URL`; it is not a runtime setting. `DATABASE_URL` must use `postgresql+psycopg://`. Production requires `sslmode=require`, `verify-ca` or `verify-full`.

## Neon

Use only the Neon `dev` branch in Singapore. Role provisioning and `alembic upgrade head` use the direct owner URL. Isolation tests use `NEON_POOLED_URL`'s host, database and parameters with the credentials replaced by `rag_app` and its password; no owner connection goes through the pooler. Neon checks are manual-gated and never run in CI. Prefer `verify-full`; report any fallback to `require` and its reason. Readiness wakes Neon, so uptime monitoring must call liveness only.

Before Neon commands, load the four settings from the ignored `.env.local` into the current PowerShell process (this does not display their values):

```powershell
$neonSettings = @{}
Get-Content .env.local | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
        $neonSettings[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'")
    }
}
foreach ($name in @('DATABASE_ADMIN_URL', 'NEON_POOLED_URL', 'RAG_APP_PASSWORD', 'RAG_WORKER_PASSWORD')) {
    if (-not $neonSettings[$name]) { throw "$name is missing from .env.local" }
    [Environment]::SetEnvironmentVariable($name, $neonSettings[$name], 'Process')
}
```

Use direct and pooled URLs copied from the same `dev` branch and database. Check that the admin hostname resolves before provisioning; if DNS lookup fails, refresh the connection details from the Neon `dev` branch and retry after the hostname resolves. Run `uv run --project backend python scripts/provision_roles.py` from the repository root only after this check succeeds.

## Health endpoints

`GET /api/livez` performs no database I/O and is appropriate for uptime checks. `GET /api/readyz` runs `SELECT 1` with a short statement timeout and reports only `postgres: ok|down`; it may wake a suspended Neon compute instance.
