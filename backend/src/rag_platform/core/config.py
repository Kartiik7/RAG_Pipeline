from typing import Literal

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
        return self

    @property
    def api_docs_enabled(self) -> bool:
        return self.environment != "production"
