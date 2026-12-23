import ipaddress
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

Environment = Literal["local", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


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
