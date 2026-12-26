"""Durable tenant-scoped jobs and restricted worker access."""

from alembic import op

revision = "0003_jobs"
down_revision = "0002_auth_sessions_and_quotas"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE jobs (
        id uuid CONSTRAINT pk_jobs PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        type text NOT NULL,
        payload jsonb NOT NULL,
        status text NOT NULL DEFAULT 'queued',
        attempts integer NOT NULL DEFAULT 0,
        max_attempts integer NOT NULL DEFAULT 3,
        run_after timestamptz NOT NULL DEFAULT now(),
        lease_owner text,
        lease_expires_at timestamptz,
        heartbeat_at timestamptz,
        last_error_kind text,
        last_error_code text,
        dedupe_key text,
        request_id text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        started_at timestamptz,
        finished_at timestamptz,
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT fk_jobs_tenant_id_workspaces FOREIGN KEY (tenant_id)
            REFERENCES workspaces(id) ON DELETE CASCADE,
        CONSTRAINT ck_jobs_type CHECK (length(type) BETWEEN 1 AND 100),
        CONSTRAINT ck_jobs_payload_object CHECK (jsonb_typeof(payload) = 'object'),
        CONSTRAINT ck_jobs_payload_size CHECK (octet_length(payload::text) <= 8192),
        CONSTRAINT ck_jobs_status CHECK (
            status IN ('queued', 'running', 'retry_wait', 'succeeded', 'failed')
        ),
        CONSTRAINT ck_jobs_attempts CHECK (attempts >= 0 AND max_attempts BETWEEN 1 AND 10
                                           AND attempts <= max_attempts),
        CONSTRAINT ck_jobs_lease_owner CHECK (lease_owner IS NULL OR length(lease_owner) <= 128),
        CONSTRAINT ck_jobs_dedupe_key CHECK (dedupe_key IS NULL OR length(dedupe_key) <= 255),
        CONSTRAINT ck_jobs_request_id CHECK (length(request_id) BETWEEN 1 AND 128),
        CONSTRAINT ck_jobs_last_error_kind CHECK (
            last_error_kind IS NULL OR last_error_kind IN ('permanent', 'transient')
        ),
        CONSTRAINT ck_jobs_last_error_code CHECK (
            last_error_code IS NULL OR last_error_code IN (
                'unknown_job_type', 'invalid_payload', 'permanent_error',
                'transient_error', 'timeout', 'unexpected_error'
            )
        ),
        CONSTRAINT ck_jobs_error_pair CHECK (
            (last_error_kind IS NULL) = (last_error_code IS NULL)
        ),
        CONSTRAINT ck_jobs_lease_state CHECK (
            (status = 'running' AND lease_owner IS NOT NULL
             AND lease_expires_at IS NOT NULL AND heartbeat_at IS NOT NULL
             AND finished_at IS NULL)
            OR
            (status <> 'running' AND lease_owner IS NULL
             AND lease_expires_at IS NULL AND heartbeat_at IS NULL)
        ),
        CONSTRAINT ck_jobs_finished_state CHECK (
            (status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL)
        )
    )
    """)
    op.execute(
        "CREATE INDEX ix_jobs_claim ON jobs (run_after, created_at, id) "
        "WHERE status IN ('queued', 'retry_wait')"
    )
    op.execute(
        "CREATE INDEX ix_jobs_lease_expiry ON jobs (lease_expires_at) WHERE status = 'running'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_jobs_live_type_dedupe ON jobs (type, dedupe_key) "
        "WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running', 'retry_wait')"
    )

    op.execute("ALTER TABLE jobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE jobs FORCE ROW LEVEL SECURITY")
    op.execute("""
    CREATE POLICY jobs_app_select ON jobs FOR SELECT TO rag_app
    USING (tenant_id = current_tenant_id())
    """)
    op.execute("""
    CREATE POLICY jobs_app_insert ON jobs FOR INSERT TO rag_app
    WITH CHECK (tenant_id = current_tenant_id())
    """)
    op.execute("CREATE POLICY jobs_worker_select ON jobs FOR SELECT TO rag_worker USING (true)")
    op.execute("""
    CREATE POLICY jobs_worker_update ON jobs FOR UPDATE TO rag_worker
    USING (true) WITH CHECK (true)
    """)

    op.execute("REVOKE ALL PRIVILEGES ON TABLE jobs FROM PUBLIC, rag_app, rag_worker")
    op.execute("GRANT SELECT ON TABLE jobs TO rag_app")
    op.execute("""
    GRANT INSERT (tenant_id, type, payload, max_attempts, run_after, dedupe_key, request_id)
    ON TABLE jobs TO rag_app
    """)
    op.execute("GRANT SELECT ON TABLE jobs TO rag_worker")
    op.execute("""
    GRANT UPDATE (
        status, attempts, run_after, lease_owner, lease_expires_at, heartbeat_at,
        last_error_kind, last_error_code, started_at, finished_at, updated_at
    ) ON TABLE jobs TO rag_worker
    """)

    op.execute("ALTER POLICY workspaces_select ON workspaces TO rag_app, rag_worker")
    op.execute("ALTER POLICY workspaces_delete ON workspaces TO rag_app, rag_worker")
    op.execute("ALTER POLICY memberships_select ON memberships TO rag_app, rag_worker")
    op.execute("GRANT EXECUTE ON FUNCTION current_tenant_id(), current_user_id() TO rag_worker")
    op.execute("REVOKE ALL PRIVILEGES ON TABLE workspaces, memberships FROM rag_worker")
    op.execute("GRANT SELECT, DELETE ON TABLE workspaces TO rag_worker")
    op.execute("GRANT SELECT ON TABLE memberships TO rag_worker")

    op.execute("GRANT SELECT (id, kind, expires_at), DELETE ON TABLE users TO rag_worker")
    op.execute("GRANT SELECT (expires_at), DELETE ON TABLE sessions TO rag_worker")
    op.execute("GRANT SELECT (expires_at), DELETE ON TABLE auth_flows TO rag_worker")
    op.execute("GRANT SELECT (window_start), DELETE ON TABLE quota_usage TO rag_worker")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON TABLE users, sessions, auth_flows, quota_usage FROM rag_worker")
    op.execute("REVOKE SELECT (id, kind, expires_at) ON TABLE users FROM rag_worker")
    op.execute("REVOKE SELECT (expires_at) ON TABLE sessions, auth_flows FROM rag_worker")
    op.execute("REVOKE SELECT (window_start) ON TABLE quota_usage FROM rag_worker")
    op.execute("REVOKE SELECT, DELETE ON TABLE workspaces FROM rag_worker")
    op.execute("REVOKE SELECT ON TABLE memberships FROM rag_worker")
    op.execute("REVOKE EXECUTE ON FUNCTION current_tenant_id(), current_user_id() FROM rag_worker")
    op.execute("ALTER POLICY workspaces_select ON workspaces TO rag_app")
    op.execute("ALTER POLICY workspaces_delete ON workspaces TO rag_app")
    op.execute("ALTER POLICY memberships_select ON memberships TO rag_app")
    op.execute("DROP TABLE jobs")
