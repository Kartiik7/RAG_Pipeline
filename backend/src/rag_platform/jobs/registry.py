from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.db.transactions import TenantConnection, tenant_transaction

PERMANENT_ERROR_CODES = frozenset(
    {
        "unknown_job_type",
        "invalid_payload",
        "permanent_error",
        "encrypted",
        "corrupt_pdf",
        "no_text_layer",
        "too_many_pages",
        "empty_content",
        "parse_failed",
        "embedding_failed",
        "index_capacity",
        "index_failed",
        "index_unavailable",
    }
)
TRANSIENT_ERROR_CODES = frozenset(
    {
        "transient_error",
        "timeout",
        "unexpected_error",
        "parse_timeout",
        "parse_failed",
        "resource_limit",
        "index_unavailable",
    }
)


class UnknownJobType(ValueError):
    def __init__(self) -> None:
        super().__init__("Unknown job type.")


class InvalidJobPayload(ValueError):
    def __init__(self) -> None:
        super().__init__("Job payload is invalid.")


class PermanentJobError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code if code in PERMANENT_ERROR_CODES else "permanent_error"
        super().__init__(self.code)


class TransientJobError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code if code in TRANSIENT_ERROR_CODES else "transient_error"
        super().__init__(self.code)


@dataclass(frozen=True)
class JobContext:
    engine: AsyncEngine
    job_id: UUID
    tenant_id: UUID
    attempt: int
    request_id: str

    @asynccontextmanager
    async def tenant_transaction(self) -> AsyncIterator[TenantConnection]:
        """Open tenant-scoped access for the tenant stored on the claimed job row."""
        async with tenant_transaction(self.engine, self.tenant_id) as connection:
            yield connection


JobHandler = Callable[[JobContext, BaseModel], Awaitable[None]]


@dataclass(frozen=True)
class JobDefinition:
    payload_model: type[BaseModel]
    timeout_seconds: float
    max_attempts: int = 3
    handler: JobHandler | None = None

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("Job timeout must be positive.")
        if not 1 <= self.max_attempts <= 10:
            raise ValueError("Job max_attempts must be between 1 and 10.")


@dataclass
class JobRegistry:
    definitions: dict[str, JobDefinition] = field(default_factory=dict)

    def register(self, job_type: str, definition: JobDefinition) -> None:
        if not 1 <= len(job_type) <= 100:
            raise ValueError("Job type length must be between 1 and 100.")
        if job_type in self.definitions:
            raise ValueError("Job type is already registered.")
        self.definitions[job_type] = definition

    def get(self, job_type: str) -> JobDefinition:
        try:
            return self.definitions[job_type]
        except KeyError as exc:
            raise UnknownJobType() from exc

    def validate_payload(self, job_type: str, payload: Any) -> BaseModel:
        definition = self.get(job_type)
        try:
            return definition.payload_model.model_validate(payload)
        except ValidationError as exc:
            raise InvalidJobPayload() from exc


# Job handlers are registered by the API and worker entry points.
DEFAULT_REGISTRY = JobRegistry()
