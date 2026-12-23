"""Identity, workspaces, memberships, and tenant RLS."""

from alembic import op

revision = "0001_identity_workspaces_rls"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE users (
        id uuid CONSTRAINT pk_users PRIMARY KEY DEFAULT gen_random_uuid(),
        kind text CONSTRAINT ck_users_kind CHECK (kind IN ('registered', 'guest')),
        display_name text,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz,
        CONSTRAINT ck_users_expiry CHECK (expires_at IS NULL OR expires_at > created_at)
    )
    """)
    op.execute("""
    CREATE TABLE identities (
        id uuid CONSTRAINT pk_identities PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL,
        provider text NOT NULL CONSTRAINT ck_identities_provider CHECK (provider IN ('google', 'github')),
        subject text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT fk_identities_user_id_users FOREIGN KEY (user_id)
            REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT uq_identities_provider_subject UNIQUE (provider, subject)
    )
    """)
    op.execute("CREATE INDEX ix_identities_user_id ON identities (user_id)")
    op.execute("""
    CREATE TABLE workspaces (
        id uuid CONSTRAINT pk_workspaces PRIMARY KEY DEFAULT gen_random_uuid(),
        kind text NOT NULL CONSTRAINT ck_workspaces_kind CHECK (kind IN ('personal', 'guest', 'demo')),
        name text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz,
        CONSTRAINT ck_workspaces_expiry CHECK (expires_at IS NULL OR expires_at > created_at)
    )
    """)
    op.execute("""
    CREATE TABLE memberships (
        id uuid CONSTRAINT pk_memberships PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        user_id uuid NOT NULL,
        role text NOT NULL CONSTRAINT ck_memberships_role CHECK (role IN ('owner', 'member', 'reader')),
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT fk_memberships_tenant_id_workspaces FOREIGN KEY (tenant_id)
            REFERENCES workspaces(id) ON DELETE CASCADE,
        CONSTRAINT fk_memberships_user_id_users FOREIGN KEY (user_id)
            REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT uq_memberships_tenant_user UNIQUE (tenant_id, user_id)
    )
    """)
    op.execute("CREATE INDEX ix_memberships_user_id ON memberships (user_id)")
    op.execute("""
    CREATE FUNCTION current_tenant_id() RETURNS uuid
    LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$
    """)
    op.execute("""
    CREATE FUNCTION current_user_id() RETURNS uuid
    LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$
    """)
    op.execute("REVOKE ALL ON FUNCTION current_tenant_id() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION current_user_id() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION current_tenant_id() TO rag_app")
    op.execute("GRANT EXECUTE ON FUNCTION current_user_id() TO rag_app")

    op.execute("ALTER TABLE workspaces ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE workspaces FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE memberships ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE memberships FORCE ROW LEVEL SECURITY")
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
    op.execute("""
    CREATE POLICY workspaces_insert ON workspaces FOR INSERT TO rag_app
    WITH CHECK (id = current_tenant_id())
    """)
    op.execute("""
    CREATE POLICY workspaces_update ON workspaces FOR UPDATE TO rag_app
    USING (id = current_tenant_id()) WITH CHECK (id = current_tenant_id())
    """)
    op.execute("""
    CREATE POLICY workspaces_delete ON workspaces FOR DELETE TO rag_app
    USING (id = current_tenant_id())
    """)
    op.execute("""
    CREATE POLICY memberships_select ON memberships FOR SELECT TO rag_app
    USING (tenant_id = current_tenant_id() OR user_id = current_user_id())
    """)
    op.execute("""
    CREATE POLICY memberships_insert ON memberships FOR INSERT TO rag_app
    WITH CHECK (tenant_id = current_tenant_id())
    """)
    op.execute("""
    CREATE POLICY memberships_update ON memberships FOR UPDATE TO rag_app
    USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id())
    """)
    op.execute("""
    CREATE POLICY memberships_delete ON memberships FOR DELETE TO rag_app
    USING (tenant_id = current_tenant_id())
    """)

    op.execute("GRANT SELECT, INSERT, UPDATE ON users TO rag_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON identities TO rag_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON workspaces TO rag_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON memberships TO rag_app")


def downgrade() -> None:
    op.execute("DROP POLICY workspaces_select ON workspaces")
    op.execute("DROP TABLE memberships")
    op.execute("DROP TABLE workspaces")
    op.execute("DROP TABLE identities")
    op.execute("DROP TABLE users")
    op.execute("DROP FUNCTION current_user_id()")
    op.execute("DROP FUNCTION current_tenant_id()")
