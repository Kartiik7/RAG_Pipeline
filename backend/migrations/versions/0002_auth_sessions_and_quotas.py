"""Server-side sessions, OAuth flow state, and atomic quota counters."""

from alembic import op

revision = "0002_auth_sessions_and_quotas"
down_revision = "0001_identity_workspaces_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP POLICY workspaces_select ON workspaces")
    op.execute("""
    CREATE POLICY workspaces_select ON workspaces FOR SELECT TO rag_app
    USING (
        id = current_tenant_id()
        OR (kind = 'demo' AND current_user_id() IS NOT NULL)
        OR EXISTS (
            SELECT 1 FROM memberships m
            WHERE m.tenant_id = workspaces.id AND m.user_id = current_user_id()
        )
    )
    """)

    op.execute("""
    CREATE TABLE sessions (
        id uuid CONSTRAINT pk_sessions PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL,
        token_hash bytea NOT NULL,
        csrf_token text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        last_seen_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL,
        CONSTRAINT fk_sessions_user_id_users FOREIGN KEY (user_id)
            REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT uq_sessions_token_hash UNIQUE (token_hash),
        CONSTRAINT ck_sessions_token_hash_length CHECK (octet_length(token_hash) = 32),
        CONSTRAINT ck_sessions_expiry CHECK (expires_at > created_at)
    )
    """)
    op.execute("CREATE INDEX ix_sessions_user_id ON sessions (user_id)")
    op.execute("CREATE INDEX ix_sessions_expires_at ON sessions (expires_at)")

    op.execute("""
    CREATE TABLE auth_flows (
        id uuid CONSTRAINT pk_auth_flows PRIMARY KEY DEFAULT gen_random_uuid(),
        browser_binding_hash bytea NOT NULL,
        state_hash bytea NOT NULL,
        code_verifier text NOT NULL,
        provider text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL,
        CONSTRAINT uq_auth_flows_browser_binding_hash UNIQUE (browser_binding_hash),
        CONSTRAINT uq_auth_flows_state_hash UNIQUE (state_hash),
        CONSTRAINT ck_auth_flows_binding_hash_length
            CHECK (octet_length(browser_binding_hash) = 32),
        CONSTRAINT ck_auth_flows_state_hash_length CHECK (octet_length(state_hash) = 32),
        CONSTRAINT ck_auth_flows_provider CHECK (provider IN ('google', 'github')),
        CONSTRAINT ck_auth_flows_expiry CHECK (expires_at > created_at)
    )
    """)
    op.execute("CREATE INDEX ix_auth_flows_expires_at ON auth_flows (expires_at)")

    op.execute("""
    CREATE TABLE quota_usage (
        subject text NOT NULL,
        quota_name text NOT NULL,
        window_start date NOT NULL,
        count bigint NOT NULL DEFAULT 0,
        CONSTRAINT pk_quota_usage PRIMARY KEY (subject, quota_name, window_start),
        CONSTRAINT ck_quota_usage_count CHECK (count >= 0)
    )
    """)

    op.execute("REVOKE ALL ON TABLE sessions, auth_flows, quota_usage FROM PUBLIC")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE sessions TO rag_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON TABLE auth_flows TO rag_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE quota_usage TO rag_app")
    op.execute("GRANT DELETE ON TABLE users TO rag_app")


def downgrade() -> None:
    op.execute("DROP TABLE quota_usage")
    op.execute("DROP TABLE auth_flows")
    op.execute("DROP TABLE sessions")
    op.execute("DROP POLICY workspaces_select ON workspaces")
    op.execute("""
    CREATE POLICY workspaces_select ON workspaces FOR SELECT TO rag_app
    USING (
        id = current_tenant_id()
        OR EXISTS (
            SELECT 1 FROM memberships m
            WHERE m.tenant_id = workspaces.id AND m.user_id = current_user_id()
        )
    )
    """)
    op.execute("REVOKE DELETE ON TABLE users FROM rag_app")
