import ipaddress
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

Environment = Literal["local", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
BlobStoreKind = Literal["local", "oci"]
FusionMethod = Literal["rrf", "dbsf"]
RerankerChoice = Literal["minilm", "none"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    environment: Environment = "local"
    log_level: LogLevel = "INFO"
    app_version: str = "0.1.0"
    database_url: SecretStr | None = None
    database_pool_size: int = 5
    database_max_overflow: int = 5
    database_pool_timeout_seconds: int = 10
    database_connect_timeout_seconds: int = 10
    public_base_url: str = "http://localhost:8000"
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    registered_session_absolute_seconds: int = 14 * 24 * 60 * 60
    registered_session_idle_seconds: int = 3 * 24 * 60 * 60
    guest_session_absolute_seconds: int = 24 * 60 * 60
    session_touch_interval_seconds: int = 5 * 60
    guest_upload_limit: int = 3
    guest_upload_bytes_limit: int = 10 * 1024 * 1024
    guest_upload_pages_limit: int = 30
    guest_questions_per_day: int = 20
    guest_sessions_per_hour_per_ip: int = 5
    guest_sessions_per_day_per_ip: int = 20
    guest_sessions_global_per_day: int = 500
    auth_rate_limit_per_minute: int = 20
    api_rate_limit_per_minute: int = 300
    session_rate_limit_per_minute: int = 120
    trusted_proxy_cidrs: str = ""
    worker_wake_address: str | None = None
    blob_store: BlobStoreKind = "local"
    blob_local_root: str = ".data/blobs"
    oci_s3_endpoint: str | None = None
    oci_s3_region: str | None = None
    oci_s3_bucket: str | None = None
    oci_s3_access_key: SecretStr | None = None
    oci_s3_secret_key: SecretStr | None = None
    registered_upload_bytes_limit: int = 20 * 1024 * 1024
    workspace_document_limit: int = 50
    workspace_stored_bytes_limit: int = 300 * 1024 * 1024
    user_uploads_per_day: int = 25
    global_upload_bytes_per_day: int = 1024 * 1024 * 1024
    upload_rate_limit_per_minute: int = 10
    blob_orphan_grace_seconds: int = 24 * 60 * 60
    blob_reconcile_delete_ceiling: int = 100
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_alias: str = "chunks_active"
    qdrant_timeout_seconds: int = 15
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_model_path: str = ".data/models/embedding"
    embedding_batch_size: int = 32
    embedding_threads: int = 2
    reranker_model_path: str = ".data/models/reranker"
    retrieval_dense_k: int = 30
    retrieval_bm25_k: int = 30
    retrieval_fused_k: int = 20
    retrieval_final_k: int = 6
    retrieval_context_tokens: int = 3000
    fusion_method: FusionMethod = "rrf"
    rrf_k: int | None = None
    rrf_weights: str | None = None
    reranker: RerankerChoice = "minilm"
    rerank_max_candidates: int = 20
    retrieval_timeout_seconds: int = 10
    retrieval_concurrency: int = 2
    retrieval_busy_wait_seconds: float = 2.0
    query_max_chars: int = 1000

    @field_validator(
        "database_pool_size",
        "database_pool_timeout_seconds",
        "database_connect_timeout_seconds",
    )
    @classmethod
    def positive_database_setting(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Database setting must be positive.")
        return value

    @field_validator("database_max_overflow")
    @classmethod
    def nonnegative_database_overflow(cls, value: int) -> int:
        if value < 0:
            raise ValueError("Database max overflow must be nonnegative.")
        return value

    @field_validator(
        "registered_session_absolute_seconds",
        "registered_session_idle_seconds",
        "guest_session_absolute_seconds",
        "session_touch_interval_seconds",
        "guest_upload_limit",
        "guest_upload_bytes_limit",
        "guest_upload_pages_limit",
        "guest_questions_per_day",
        "guest_sessions_per_hour_per_ip",
        "guest_sessions_per_day_per_ip",
        "guest_sessions_global_per_day",
        "auth_rate_limit_per_minute",
        "api_rate_limit_per_minute",
        "session_rate_limit_per_minute",
        "registered_upload_bytes_limit",
        "workspace_document_limit",
        "workspace_stored_bytes_limit",
        "user_uploads_per_day",
        "global_upload_bytes_per_day",
        "upload_rate_limit_per_minute",
        "blob_orphan_grace_seconds",
        "blob_reconcile_delete_ceiling",
        "qdrant_timeout_seconds",
        "embedding_batch_size",
        "embedding_threads",
        "retrieval_dense_k",
        "retrieval_bm25_k",
        "retrieval_fused_k",
        "retrieval_final_k",
        "retrieval_context_tokens",
        "rerank_max_candidates",
        "retrieval_timeout_seconds",
        "retrieval_concurrency",
        "query_max_chars",
    )
    @classmethod
    def positive_auth_setting(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Authentication and limit settings must be positive.")
        return value

    @field_validator("public_base_url")
    @classmethod
    def validate_public_base_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("PUBLIC_BASE_URL must be an HTTP origin without a path.")
        return value.rstrip("/")

    @field_validator("trusted_proxy_cidrs")
    @classmethod
    def validate_proxy_cidrs(cls, value: str) -> str:
        try:
            for network in filter(None, (item.strip() for item in value.split(","))):
                ipaddress.ip_network(network, strict=False)
        except ValueError as exc:
            raise ValueError("TRUSTED_PROXY_CIDRS must contain valid CIDR networks.") from exc
        return value

    @model_validator(mode="after")
    def validate_database_settings(self) -> "Settings":
        if self.retrieval_busy_wait_seconds <= 0:
            raise ValueError("Retrieval busy wait must be positive.")
        if self.rrf_k is not None and self.rrf_k <= 0:
            raise ValueError("RRF_K must be positive when set.")
        if self.rrf_weights is not None:
            try:
                weights = tuple(float(value.strip()) for value in self.rrf_weights.split(","))
            except ValueError as exc:
                raise ValueError("RRF_WEIGHTS must contain two positive numbers.") from exc
            if len(weights) != 2 or any(value <= 0 for value in weights):
                raise ValueError("RRF_WEIGHTS must contain two positive numbers.")
        qdrant_url = urlsplit(self.qdrant_url)
        if (
            qdrant_url.scheme not in {"http", "https"}
            or not qdrant_url.hostname
            or qdrant_url.username is not None
            or qdrant_url.password is not None
            or qdrant_url.query
            or qdrant_url.fragment
        ):
            raise ValueError("QDRANT_URL must be an HTTP origin without credentials or query data.")
        if self.environment not in ("local", "test") and qdrant_url.scheme != "https":
            raise ValueError("QDRANT_URL must use HTTPS outside local and test.")
        if not self.qdrant_collection_alias.strip() or not self.embedding_model.strip():
            raise ValueError("Qdrant alias and embedding model must be nonempty.")
        if self.environment == "production" and (
            self.qdrant_api_key is None or not self.qdrant_api_key.get_secret_value()
        ):
            raise ValueError("Production requires QDRANT_API_KEY.")
        if self.environment != "test" and self.database_url is None:
            raise ValueError("DATABASE_URL is required outside test environment.")
        if self.database_url is not None:
            url = make_url(self.database_url.get_secret_value())
            if url.drivername != "postgresql+psycopg":
                raise ValueError("DATABASE_URL must use postgresql+psycopg.")
            if self.environment not in ("local", "test"):
                sslmode = url.query.get("sslmode")
                if isinstance(sslmode, tuple):
                    sslmode = sslmode[0]
                if sslmode not in {"require", "verify-ca", "verify-full"}:
                    raise ValueError("DATABASE_URL requires a secure sslmode.")
        if self.environment == "production" and not self.enabled_providers:
            raise ValueError("Production requires at least one configured OAuth provider.")
        if self.environment == "production" and not self.public_base_url.startswith("https://"):
            raise ValueError("PUBLIC_BASE_URL must use HTTPS in production.")
        if self.environment == "production" and self.blob_store != "oci":
            raise ValueError("Production requires BLOB_STORE=oci.")
        if self.blob_store == "oci":
            if (
                not self.oci_s3_endpoint
                or not self.oci_s3_region
                or not self.oci_s3_bucket
                or self.oci_s3_access_key is None
                or not self.oci_s3_access_key.get_secret_value()
                or self.oci_s3_secret_key is None
                or not self.oci_s3_secret_key.get_secret_value()
            ):
                raise ValueError("OCI blob storage settings are incomplete.")
            endpoint = self.oci_s3_endpoint or ""
            if self.environment not in ("local", "test") and not endpoint.startswith("https://"):
                raise ValueError("OCI_S3_ENDPOINT must use HTTPS outside local and test.")
        return self

    @property
    def enabled_providers(self) -> tuple[str, ...]:
        providers: list[str] = []
        if self.google_client_id and self.google_client_secret:
            providers.append("google")
        if self.github_client_id and self.github_client_secret:
            providers.append("github")
        return tuple(providers)

    @property
    def trusted_proxy_networks(self) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        return tuple(
            ipaddress.ip_network(item.strip(), strict=False)
            for item in self.trusted_proxy_cidrs.split(",")
            if item.strip()
        )

    @property
    def api_docs_enabled(self) -> bool:
        return self.environment != "production"


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    environment: Environment = "local"
    log_level: LogLevel = "INFO"
    worker_database_url: SecretStr | None = None
    worker_wake_host: str = "127.0.0.1"
    worker_wake_port: int = 8765
    worker_lease_seconds: int = 120
    worker_heartbeat_seconds: int = 30
    worker_sweep_seconds: int = 3600
    worker_maintenance_seconds: int = 3600
    guest_upload_pages_limit: int = 30
    ingest_max_pages: int = 100
    ingest_parse_timeout_seconds: int = 300
    ingest_num_threads: int = 2
    chunk_max_tokens: int = 400
    chunk_tokenizer: str = "BAAI/bge-small-en-v1.5"
    chunk_tokenizer_revision: str = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
    chunk_tokenizer_path: str | None = None
    docling_artifacts_path: str | None = None
    blob_store: BlobStoreKind = "local"
    blob_local_root: str = ".data/blobs"
    oci_s3_endpoint: str | None = None
    oci_s3_region: str | None = None
    oci_s3_bucket: str | None = None
    oci_s3_access_key: SecretStr | None = None
    oci_s3_secret_key: SecretStr | None = None
    blob_orphan_grace_seconds: int = 24 * 60 * 60
    blob_reconcile_delete_ceiling: int = 100
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_alias: str = "chunks_active"
    qdrant_timeout_seconds: int = 15
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_model_path: str = ".data/models/embedding"
    embedding_batch_size: int = 32
    embedding_threads: int = 2
    index_upsert_batch: int = 128
    index_max_points: int = 150_000
    index_orphan_grace_hours: int = 24
    index_reconcile_days: int = 7
    index_reconcile_max_deletes: int = 500

    @field_validator(
        "worker_wake_port",
        "worker_lease_seconds",
        "worker_heartbeat_seconds",
        "worker_sweep_seconds",
        "worker_maintenance_seconds",
        "guest_upload_pages_limit",
        "ingest_max_pages",
        "ingest_parse_timeout_seconds",
        "ingest_num_threads",
        "chunk_max_tokens",
        "qdrant_timeout_seconds",
        "embedding_batch_size",
        "embedding_threads",
        "index_upsert_batch",
        "index_max_points",
        "index_orphan_grace_hours",
        "index_reconcile_days",
        "index_reconcile_max_deletes",
    )
    @classmethod
    def positive_worker_setting(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Worker settings must be positive.")
        return value

    @model_validator(mode="after")
    def validate_worker_settings(self) -> "WorkerSettings":
        if self.chunk_max_tokens > 512:
            raise ValueError(
                "CHUNK_MAX_TOKENS must not exceed the selected model's 512-token limit."
            )
        if self.ingest_max_pages > 1000 or self.guest_upload_pages_limit > 1000:
            raise ValueError("Ingestion page limits must not exceed 1000 pages.")
        if self.worker_wake_port > 65535:
            raise ValueError("WORKER_WAKE_PORT must be between 1 and 65535.")
        if self.worker_heartbeat_seconds >= self.worker_lease_seconds:
            raise ValueError("Worker heartbeat interval must be shorter than its lease.")
        qdrant_url = urlsplit(self.qdrant_url)
        if (
            qdrant_url.scheme not in {"http", "https"}
            or not qdrant_url.hostname
            or qdrant_url.username is not None
            or qdrant_url.password is not None
            or qdrant_url.query
            or qdrant_url.fragment
        ):
            raise ValueError("QDRANT_URL must be an HTTP origin without credentials or query data.")
        if self.environment not in ("local", "test") and qdrant_url.scheme != "https":
            raise ValueError("QDRANT_URL must use HTTPS outside local and test.")
        if not self.qdrant_collection_alias.strip() or not self.embedding_model.strip():
            raise ValueError("Qdrant collection alias and embedding model must be nonempty.")
        if self.environment == "production" and (
            self.qdrant_api_key is None or not self.qdrant_api_key.get_secret_value()
        ):
            raise ValueError("Production requires QDRANT_API_KEY.")
        if self.worker_database_url is None:
            raise ValueError("WORKER_DATABASE_URL is required.")
        url = make_url(self.worker_database_url.get_secret_value())
        if url.drivername != "postgresql+psycopg":
            raise ValueError("WORKER_DATABASE_URL must use postgresql+psycopg.")
        if self.environment not in ("local", "test"):
            sslmode = url.query.get("sslmode")
            if isinstance(sslmode, tuple):
                sslmode = sslmode[0]
            if sslmode not in {"require", "verify-ca", "verify-full"}:
                raise ValueError("WORKER_DATABASE_URL requires a secure sslmode.")
        if self.environment == "production" and self.blob_store != "oci":
            raise ValueError("Production requires BLOB_STORE=oci.")
        if self.blob_store == "oci":
            if (
                not self.oci_s3_endpoint
                or not self.oci_s3_region
                or not self.oci_s3_bucket
                or self.oci_s3_access_key is None
                or not self.oci_s3_access_key.get_secret_value()
                or self.oci_s3_secret_key is None
                or not self.oci_s3_secret_key.get_secret_value()
            ):
                raise ValueError("OCI blob storage settings are incomplete.")
            endpoint = self.oci_s3_endpoint or ""
            if self.environment not in ("local", "test") and not endpoint.startswith("https://"):
                raise ValueError("OCI_S3_ENDPOINT must use HTTPS outside local and test.")
        return self
