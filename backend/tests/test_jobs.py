from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from rag_platform.core.request_context import request_id_var
from rag_platform.db.transactions import TenantConnection
from rag_platform.jobs.enqueue import MAX_PAYLOAD_BYTES, _stored_dedupe_key, enqueue_job
from rag_platform.jobs.queue import retry_delay_seconds
from rag_platform.jobs.registry import (
    DEFAULT_REGISTRY,
    InvalidJobPayload,
    JobDefinition,
    JobRegistry,
    UnknownJobType,
)
from rag_platform.jobs.wake import wake_worker

pytestmark = pytest.mark.unit


class _IdentifierPayload(BaseModel):
    item_id: UUID


class _LargePayload(BaseModel):
    object_id: str


class _MappingResult:
    def __init__(self, row: dict[str, Any] | None) -> None:
        self.row = row

    def mappings(self) -> "_MappingResult":
        return self

    def one(self) -> dict[str, Any]:
        assert self.row is not None
        return self.row

    def one_or_none(self) -> dict[str, Any] | None:
        return self.row


class _TenantConnection:
    def __init__(self, results: list[dict[str, Any] | None] | None = None) -> None:
        self.results = list(results or [])
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: str, parameters: dict[str, Any] | None = None) -> Any:
        self.calls.append((statement, parameters or {}))
        row = self.results.pop(0) if self.results else None
        return _MappingResult(row)


def _registry(payload_model: type[BaseModel] = _IdentifierPayload) -> JobRegistry:
    registry = JobRegistry()
    registry.register("test.identifier", JobDefinition(payload_model, timeout_seconds=5))
    return registry


def _row(tenant_id: UUID, request_id: str) -> dict[str, Any]:
    return {
        "id": uuid4(),
        "tenant_id": tenant_id,
        "type": "test.identifier",
        "payload": {"item_id": str(uuid4())},
        "attempts": 0,
        "max_attempts": 3,
        "run_after": datetime.now(UTC),
        "lease_owner": None,
        "request_id": request_id,
    }


@pytest.mark.asyncio
async def test_unknown_and_invalid_job_payloads_fail_before_database_write() -> None:
    connection = _TenantConnection()
    with pytest.raises(UnknownJobType):
        await enqueue_job(
            cast(TenantConnection, connection),
            uuid4(),
            "unknown",
            {},
            registry=JobRegistry(),
        )
    with pytest.raises(InvalidJobPayload):
        await enqueue_job(
            cast(TenantConnection, connection),
            uuid4(),
            "test.identifier",
            {"item_id": "invalid-uuid"},
            registry=_registry(),
        )
    assert connection.calls == []


@pytest.mark.asyncio
async def test_oversized_payload_fails_before_database_write() -> None:
    class LargeIdentifier(BaseModel):
        object_id: str

    connection = _TenantConnection()
    registry = _registry(LargeIdentifier)
    with pytest.raises(ValueError, match="exceeds the permitted size"):
        await enqueue_job(
            cast(TenantConnection, connection),
            uuid4(),
            "test.identifier",
            {"object_id": "x" * (MAX_PAYLOAD_BYTES + 1)},
            registry=registry,
        )
    assert connection.calls == []


@pytest.mark.asyncio
async def test_enqueue_stores_request_id_and_identifier_payload() -> None:
    tenant_id = uuid4()
    request_token = request_id_var.set("request-123")
    connection = _TenantConnection([_row(tenant_id, "request-123")])
    try:
        job = await enqueue_job(
            cast(TenantConnection, connection),
            tenant_id,
            "test.identifier",
            {"item_id": str(uuid4())},
            registry=_registry(),
        )
    finally:
        request_id_var.reset(request_token)

    assert job.request_id == "request-123"
    assert job.tenant_id == tenant_id
    assert connection.calls[0][1]["request_id"] == "request-123"
    assert connection.calls[0][1]["max_attempts"] == 3


@pytest.mark.asyncio
async def test_live_duplicate_dedupe_returns_existing_job() -> None:
    tenant_id = uuid4()
    existing = _row(tenant_id, "first-request")
    connection = _TenantConnection([None, existing])
    request_token = request_id_var.set("second-request")
    try:
        job = await enqueue_job(
            cast(TenantConnection, connection),
            tenant_id,
            "test.identifier",
            {"item_id": str(uuid4())},
            dedupe_key="source-object-1",
            registry=_registry(),
        )
    finally:
        request_id_var.reset(request_token)

    assert job.id == existing["id"]
    assert job.request_id == "first-request"
    assert len(connection.calls) == 2
    assert connection.calls[0][1]["dedupe_key"] == connection.calls[1][1]["dedupe_key"]


def test_dedupe_keys_are_isolated_by_tenant_and_payload_registry_is_empty() -> None:
    key = "same-key"
    assert _stored_dedupe_key(uuid4(), key) != _stored_dedupe_key(uuid4(), key)
    assert DEFAULT_REGISTRY.definitions == {}


@pytest.mark.parametrize(
    ("attempt", "low", "nominal", "high"),
    [(1, 24, 30, 36), (2, 96, 120, 144), (3, 384, 480, 576), (4, 384, 480, 576)],
)
def test_retry_delay_has_increasing_bases_and_twenty_percent_jitter(
    attempt: int,
    low: int,
    nominal: int,
    high: int,
) -> None:
    assert retry_delay_seconds(attempt, jitter=-0.2) == low
    assert retry_delay_seconds(attempt, jitter=0) == nominal
    assert retry_delay_seconds(attempt, jitter=0.2) == high


@pytest.mark.asyncio
async def test_wake_worker_never_raises_if_worker_is_down_or_unconfigured() -> None:
    await wake_worker(None)
    await wake_worker("127.0.0.1:1")
    await wake_worker("invalid-address")
