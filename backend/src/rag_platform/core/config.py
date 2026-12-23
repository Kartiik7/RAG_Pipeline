from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    environment: Environment = "local"
    log_level: LogLevel = "INFO"
    app_version: str = "0.1.0"

    @property
    def api_docs_enabled(self) -> bool:
        return self.environment != "production"
