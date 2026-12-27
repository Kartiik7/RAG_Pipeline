"""Document metadata and global blob registry."""

from alembic import op

revision = "0004_documents"
down_revision = "0003_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE documents (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        title text NOT NULL,
        created_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        deleted_at timestamptz,
        active_version_id uuid,
        CONSTRAINT ck_documents_title CHECK (length(title) BETWEEN 1 AND 255)
    )
    """)
    op.execute("""
    CREATE TABLE document_versions (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        version_number integer NOT NULL,
        status text NOT NULL DEFAULT 'pending',
        failure_code text,
        size_bytes bigint NOT NULL,
        sha256 bytea NOT NULL,
        storage_key text NOT NULL UNIQUE,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_document_versions_number UNIQUE (document_id, version_number),
        CONSTRAINT ck_document_versions_number CHECK (version_number > 0),
        CONSTRAINT ck_document_versions_status CHECK (status IN ('pending','processing','ready','failed')),
        CONSTRAINT ck_document_versions_failure CHECK (failure_code IS NULL OR failure_code IN
            ('invalid_pdf','processing_failed','unsupported_pdf')),
        CONSTRAINT ck_document_versions_size CHECK (size_bytes > 0),
        CONSTRAINT ck_document_versions_sha CHECK (octet_length(sha256) = 32)
    )
    """)
    op.execute("""
    ALTER TABLE documents ADD CONSTRAINT fk_documents_active_version
        FOREIGN KEY (active_version_id) REFERENCES document_versions(id) ON DELETE SET NULL
    """)
    op.execute("CREATE INDEX ix_document_versions_tenant_sha256 ON document_versions (tenant_id, sha256)")
    op.execute("CREATE INDEX ix_documents_tenant_created ON documents (tenant_id, created_at DESC, id DESC)")

    for table in ("documents", "document_versions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
        CREATE POLICY {table}_select ON {table} FOR SELECT TO rag_app, rag_worker
        USING (tenant_id = current_tenant_id())
        """)
        op.execute(f"""
        CREATE POLICY {table}_insert ON {table} FOR INSERT TO rag_app
        WITH CHECK (tenant_id = current_tenant_id() AND EXISTS (
            SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
        ))
        """)
        op.execute(f"""
        CREATE POLICY {table}_update ON {table} FOR UPDATE TO rag_app
        USING (tenant_id = current_tenant_id() AND EXISTS (
            SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
        ))
        WITH CHECK (tenant_id = current_tenant_id() AND EXISTS (
            SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
        ))
        """)
        op.execute(f"""
        CREATE POLICY {table}_delete ON {table} FOR DELETE TO rag_app, rag_worker
        USING (tenant_id = current_tenant_id() AND EXISTS (
            SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
        ))
        """)

    op.execute("""
    CREATE TABLE stored_blobs (
        storage_key text PRIMARY KEY,
        version_id uuid REFERENCES document_versions(id) ON DELETE SET NULL,
        size_bytes bigint NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ck_stored_blobs_size CHECK (size_bytes > 0),
        CONSTRAINT ck_stored_blobs_key CHECK (storage_key ~ '^blobs/[0-9a-f]{32}$')
    )
    """)
    op.execute("CREATE INDEX ix_stored_blobs_orphan ON stored_blobs (created_at) WHERE version_id IS NULL")
    op.execute("REVOKE ALL PRIVILEGES ON TABLE documents, document_versions, stored_blobs FROM PUBLIC, rag_app, rag_worker")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON documents TO rag_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON document_versions TO rag_app")
    op.execute("GRANT SELECT, DELETE ON documents, document_versions TO rag_worker")
    op.execute("GRANT SELECT, INSERT ON stored_blobs TO rag_app")
    op.execute("GRANT UPDATE (version_id) ON stored_blobs TO rag_app")
    op.execute("GRANT SELECT, DELETE ON stored_blobs TO rag_worker")
    op.execute("GRANT EXECUTE ON FUNCTION current_tenant_id() TO rag_worker")

def downgrade() -> None:
    op.execute("DROP TABLE stored_blobs")
    op.execute("ALTER TABLE documents DROP CONSTRAINT fk_documents_active_version")
    op.execute("DROP TABLE document_versions")
    op.execute("DROP TABLE documents")
