"""Persist parsed chunks and ingestion metadata."""

from alembic import op

revision = "0005_ingestion"
down_revision = "0004_documents"
branch_labels = None
depends_on = None

FAILURE_CODES = (
    "invalid_pdf",
    "processing_failed",
    "unsupported_pdf",
    "encrypted",
    "corrupt_pdf",
    "no_text_layer",
    "too_many_pages",
    "parse_timeout",
    "parse_failed",
    "resource_limit",
    "empty_content",
)
JOB_ERROR_CODES = (
    "unknown_job_type",
    "invalid_payload",
    "permanent_error",
    "transient_error",
    "timeout",
    "unexpected_error",
    "encrypted",
    "corrupt_pdf",
    "no_text_layer",
    "too_many_pages",
    "parse_timeout",
    "parse_failed",
    "resource_limit",
    "empty_content",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_status")
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_failure")
    op.execute(
        "ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_status "
        "CHECK (status IN ('pending','processing','chunked','ready','failed'))"
    )
    op.execute(
        "ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_failure "
        f"CHECK (failure_code IS NULL OR failure_code IN ({_quoted(FAILURE_CODES)}))"
    )
    op.execute("ALTER TABLE document_versions ADD COLUMN parser_name text")
    op.execute("ALTER TABLE document_versions ADD COLUMN parser_version text")
    op.execute("ALTER TABLE document_versions ADD COLUMN parser_profile text")
    op.execute("ALTER TABLE document_versions ADD COLUMN chunker_version text")
    op.execute("ALTER TABLE document_versions ADD COLUMN chunker_config jsonb")
    op.execute("ALTER TABLE document_versions ADD COLUMN page_count integer")
    op.execute("ALTER TABLE document_versions ADD COLUMN chunk_count integer")
    op.execute("ALTER TABLE document_versions ADD COLUMN processed_at timestamptz")
    op.execute("ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_page_count "
               "CHECK (page_count IS NULL OR page_count > 0)")
    op.execute("ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_chunk_count "
               "CHECK (chunk_count IS NULL OR chunk_count >= 0)")
    op.execute("ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_chunker_config "
               "CHECK (chunker_config IS NULL OR jsonb_typeof(chunker_config) = 'object')")
    op.execute("ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_chunked_metadata "
               "CHECK (status <> 'chunked' OR (parser_name IS NOT NULL AND parser_version IS NOT NULL "
               "AND parser_profile IN ('standard','light') AND chunker_version IS NOT NULL "
               "AND chunker_config IS NOT NULL AND page_count IS NOT NULL AND chunk_count IS NOT NULL "
               "AND processed_at IS NOT NULL AND failure_code IS NULL))")

    op.execute("ALTER TABLE jobs DROP CONSTRAINT ck_jobs_last_error_code")
    op.execute(
        "ALTER TABLE jobs ADD CONSTRAINT ck_jobs_last_error_code "
        "CHECK (last_error_code IS NULL OR "
        f"last_error_code IN ({_quoted(JOB_ERROR_CODES)}))"
    )

    op.execute("""
    CREATE TABLE chunks (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        version_id uuid NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
        chunk_index integer NOT NULL,
        text text NOT NULL,
        token_count integer NOT NULL,
        page_start integer NOT NULL,
        page_end integer NOT NULL,
        section_path text[] NOT NULL DEFAULT '{}',
        kind text NOT NULL DEFAULT 'paragraph',
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_chunks_version_index UNIQUE (version_id, chunk_index),
        CONSTRAINT ck_chunks_index CHECK (chunk_index >= 0),
        CONSTRAINT ck_chunks_text CHECK (length(btrim(text)) > 0),
        CONSTRAINT ck_chunks_token_count CHECK (token_count > 0),
        CONSTRAINT ck_chunks_pages CHECK (page_start > 0 AND page_end >= page_start),
        CONSTRAINT ck_chunks_kind CHECK (kind IN ('paragraph','table','list','unknown'))
    )
    """)
    op.execute("CREATE INDEX ix_chunks_tenant_version ON chunks (tenant_id, version_id, chunk_index)")
    op.execute("CREATE INDEX ix_chunks_document_version ON chunks (document_id, version_id)")
    op.execute("ALTER TABLE chunks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE chunks FORCE ROW LEVEL SECURITY")
    op.execute("""
    CREATE POLICY chunks_select ON chunks FOR SELECT TO rag_app, rag_worker
    USING (tenant_id = current_tenant_id())
    """)
    op.execute("""
    CREATE POLICY chunks_insert ON chunks FOR INSERT TO rag_worker
    WITH CHECK (tenant_id = current_tenant_id() AND EXISTS (
        SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
    ))
    """)
    op.execute("""
    CREATE POLICY chunks_delete ON chunks FOR DELETE TO rag_worker
    USING (tenant_id = current_tenant_id() AND EXISTS (
        SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
    ))
    """)
    op.execute("""
    CREATE POLICY document_versions_worker_update ON document_versions FOR UPDATE TO rag_worker
    USING (tenant_id = current_tenant_id() AND EXISTS (
        SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
    ))
    WITH CHECK (tenant_id = current_tenant_id() AND EXISTS (
        SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
    ))
    """)

    op.execute("REVOKE ALL PRIVILEGES ON TABLE chunks FROM PUBLIC, rag_app, rag_worker")
    op.execute("GRANT SELECT ON TABLE chunks TO rag_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON TABLE chunks TO rag_worker")
    op.execute("""
    GRANT UPDATE (
        status, failure_code, parser_name, parser_version, parser_profile, chunker_version,
        chunker_config, page_count, chunk_count, processed_at, updated_at
    ) ON TABLE document_versions TO rag_worker
    """)


def downgrade() -> None:
    op.execute("REVOKE UPDATE ON TABLE document_versions FROM rag_worker")
    op.execute("DROP POLICY document_versions_worker_update ON document_versions")
    op.execute("DROP TABLE chunks")
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_chunked_metadata")
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_chunker_config")
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_chunk_count")
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_page_count")
    op.execute("ALTER TABLE document_versions DROP COLUMN processed_at")
    op.execute("ALTER TABLE document_versions DROP COLUMN chunk_count")
    op.execute("ALTER TABLE document_versions DROP COLUMN page_count")
    op.execute("ALTER TABLE document_versions DROP COLUMN chunker_config")
    op.execute("ALTER TABLE document_versions DROP COLUMN chunker_version")
    op.execute("ALTER TABLE document_versions DROP COLUMN parser_profile")
    op.execute("ALTER TABLE document_versions DROP COLUMN parser_version")
    op.execute("ALTER TABLE document_versions DROP COLUMN parser_name")
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_status")
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_failure")
    op.execute("ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_status "
               "CHECK (status IN ('pending','processing','ready','failed'))")
    op.execute("ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_failure "
               "CHECK (failure_code IS NULL OR failure_code IN "
               "('invalid_pdf','processing_failed','unsupported_pdf'))")
    op.execute("ALTER TABLE jobs DROP CONSTRAINT ck_jobs_last_error_code")
    op.execute("ALTER TABLE jobs ADD CONSTRAINT ck_jobs_last_error_code "
               "CHECK (last_error_code IS NULL OR "
               "last_error_code IN ('unknown_job_type','invalid_payload','permanent_error',"
               "'transient_error','timeout','unexpected_error'))")
