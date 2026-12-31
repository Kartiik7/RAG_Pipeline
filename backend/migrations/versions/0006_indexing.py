"""Record indexing metadata and grant the worker narrow publish privileges."""

from alembic import op

revision = "0006_indexing"
down_revision = "0005_ingestion"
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
    "embedding_failed",
    "index_unavailable",
    "index_capacity",
    "index_failed",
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
    "embedding_failed",
    "index_unavailable",
    "index_capacity",
    "index_failed",
)
OLD_FAILURE_CODES = FAILURE_CODES[:-4]
OLD_JOB_ERROR_CODES = JOB_ERROR_CODES[:-4]
APP_VERSION_COLUMNS = (
    "id",
    "tenant_id",
    "document_id",
    "version_number",
    "status",
    "failure_code",
    "size_bytes",
    "sha256",
    "storage_key",
    "created_at",
    "updated_at",
    "parser_name",
    "parser_version",
    "parser_profile",
    "chunker_version",
    "chunker_config",
    "page_count",
    "chunk_count",
    "processed_at",
)
EMBEDDING_COLUMNS = (
    "embedding_model",
    "embedding_revision",
    "embedding_dimension",
    "collection_name",
    "indexed_at",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.execute("ALTER TABLE document_versions ADD COLUMN embedding_model text")
    op.execute("ALTER TABLE document_versions ADD COLUMN embedding_revision text")
    op.execute("ALTER TABLE document_versions ADD COLUMN embedding_dimension integer")
    op.execute("ALTER TABLE document_versions ADD COLUMN collection_name text")
    op.execute("ALTER TABLE document_versions ADD COLUMN indexed_at timestamptz")
    op.execute(
        "ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_embedding_dimension "
        "CHECK (embedding_dimension IS NULL OR embedding_dimension > 0)"
    )
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_status")
    op.execute(
        "ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_status "
        "CHECK (status IN ('pending','processing','chunked','ready','failed','superseded'))"
    )
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_failure")
    op.execute(
        "ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_failure "
        f"CHECK (failure_code IS NULL OR failure_code IN ({_quoted(FAILURE_CODES)}))"
    )

    op.execute("ALTER TABLE jobs DROP CONSTRAINT ck_jobs_last_error_code")
    op.execute(
        "ALTER TABLE jobs ADD CONSTRAINT ck_jobs_last_error_code "
        "CHECK (last_error_code IS NULL OR "
        f"last_error_code IN ({_quoted(JOB_ERROR_CODES)}))"
    )

    op.execute("""
    CREATE POLICY documents_worker_update ON documents FOR UPDATE TO rag_worker
    USING (tenant_id = current_tenant_id() AND EXISTS (
        SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
    ))
    WITH CHECK (tenant_id = current_tenant_id() AND EXISTS (
        SELECT 1 FROM workspaces w WHERE w.id = tenant_id AND w.kind <> 'demo'
    ))
    """)

    # Preserve the app's pre-0006 version-column permissions without granting it
    # access to the new embedding metadata through its former table-level UPDATE.
    op.execute("REVOKE UPDATE ON TABLE document_versions FROM rag_app")
    op.execute(
        "GRANT UPDATE (" + ", ".join(APP_VERSION_COLUMNS) + ") "
        "ON TABLE document_versions TO rag_app"
    )
    op.execute(
        "GRANT UPDATE (" + ", ".join(EMBEDDING_COLUMNS) + ") "
        "ON TABLE document_versions TO rag_worker"
    )
    op.execute("GRANT UPDATE (active_version_id, updated_at) ON TABLE documents TO rag_worker")


def downgrade() -> None:
    op.execute("DROP POLICY documents_worker_update ON documents")
    op.execute("REVOKE UPDATE (active_version_id, updated_at) ON TABLE documents FROM rag_worker")
    op.execute(
        "REVOKE UPDATE (" + ", ".join(EMBEDDING_COLUMNS) + ") "
        "ON TABLE document_versions FROM rag_worker"
    )

    op.execute("UPDATE document_versions SET status='failed' WHERE status='superseded'")
    op.execute(
        "UPDATE document_versions SET failure_code='processing_failed' "
        "WHERE failure_code IN ('embedding_failed','index_unavailable','index_capacity','index_failed')"
    )
    op.execute(
        "UPDATE jobs SET last_error_code=CASE last_error_code "
        "WHEN 'index_unavailable' THEN 'transient_error' ELSE 'permanent_error' END "
        "WHERE last_error_code IN "
        "('embedding_failed','index_unavailable','index_capacity','index_failed')"
    )

    op.execute("ALTER TABLE jobs DROP CONSTRAINT ck_jobs_last_error_code")
    op.execute(
        "ALTER TABLE jobs ADD CONSTRAINT ck_jobs_last_error_code "
        "CHECK (last_error_code IS NULL OR "
        f"last_error_code IN ({_quoted(OLD_JOB_ERROR_CODES)}))"
    )
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_status")
    op.execute(
        "ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_status "
        "CHECK (status IN ('pending','processing','chunked','ready','failed'))"
    )
    op.execute("ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_failure")
    op.execute(
        "ALTER TABLE document_versions ADD CONSTRAINT ck_document_versions_failure "
        f"CHECK (failure_code IS NULL OR failure_code IN ({_quoted(OLD_FAILURE_CODES)}))"
    )
    op.execute(
        "ALTER TABLE document_versions DROP CONSTRAINT ck_document_versions_embedding_dimension"
    )
    for column in reversed(EMBEDDING_COLUMNS):
        op.execute(f"ALTER TABLE document_versions DROP COLUMN {column}")
