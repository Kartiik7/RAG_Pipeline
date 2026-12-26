import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from pydantic import BaseModel

from rag_platform.core.request_context import request_id_var
from rag_platform.db.transactions import TenantConnection
from rag_platform.jobs.registry import DEFAULT_REGISTRY, JobRegistry

MAX_PAYLOAD_BYTES = 4096


@dataclass(frozen=True)
class Job:
    id: UUID
    tenant_id: UUID
    type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    run_after: datetime
    lease_owner: str | None
    request_id: str


def _stored_dedupe_key(tenant_id: UUID, dedupe_key: str | None) -> str | None:
    if dedupe_key is None:
        return None
    if not dedupe_key or len(dedupe_key) > 255:
        raise ValueError("Dedupe key length must be between 1 and 255.")
    material = tenant_id.bytes + b"\0" + dedupe_key.encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _job(row: Mapping[str, Any]) -> Job:
    return Job(
        id=cast(UUID, row["id"]),
        tenant_id=cast(UUID, row["tenant_id"]),
        type=cast(str, row["type"]),
        payload=cast(dict[str, Any], row["payload"]),
        attempts=cast(int, row["attempts"]),
        max_attempts=cast(int, row["max_attempts"]),
        run_after=cast(datetime, row["run_after"]),
        lease_owner=cast(str | None, row["lease_owner"]),
        request_id=cast(str, row["request_id"]),
    )


async def enqueue_job(
    connection: TenantConnection,
    tenant_id: UUID,
    job_type: str,
    payload: Mapping[str, Any] | BaseModel,
    dedupe_key: str | None = None,
    run_after: datetime | None = None,
    *,
    registry: JobRegistry = DEFAULT_REGISTRY,
) -> Job:
    definition = registry.get(job_type)
    raw_payload: Any = (
        payload.model_dump(mode="python") if isinstance(payload, BaseModel) else payload
    )
    validated = registry.validate_payload(job_type, raw_payload)
    serialized = validated.model_dump_json()
    if len(serialized.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError("Job payload exceeds the permitted size.")
    request_id = request_id_var.get()
    if request_id is None:
        raise RuntimeError("Job enqueue requires a request ID.")
    stored_key = _stored_dedupe_key(tenant_id, dedupe_key)
    parameters = {
        "tenant_id": tenant_id,
        "job_type": job_type,
        "payload": serialized,
        "max_attempts": definition.max_attempts,
        "run_after": run_after,
        "dedupe_key": stored_key,
        "request_id": request_id,
    }
    insert = """
        INSERT INTO jobs (tenant_id, type, payload, max_attempts, run_after, dedupe_key, request_id)
        VALUES (:tenant_id, :job_type, CAST(:payload AS jsonb), :max_attempts,
                COALESCE(:run_after, now()), :dedupe_key, :request_id)
        ON CONFLICT (type, dedupe_key)
            WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running', 'retry_wait')
        DO NOTHING
        RETURNING id, tenant_id, type, payload, attempts, max_attempts, run_after, lease_owner,
                  request_id
    """
    if stored_key is None:
        result = await connection.execute(insert, parameters)
        row = result.mappings().one()
        return _job(row)

    for _ in range(3):
        result = await connection.execute(insert, parameters)
        row = result.mappings().one_or_none()
        if row is not None:
            return _job(row)
        result = await connection.execute(
            """SELECT id, tenant_id, type, payload, attempts, max_attempts, run_after,
                      lease_owner, request_id
               FROM jobs WHERE type=:job_type AND dedupe_key=:dedupe_key
                 AND status IN ('queued', 'running', 'retry_wait')
               ORDER BY created_at LIMIT 1""",
            {"job_type": job_type, "dedupe_key": stored_key},
        )
        row = result.mappings().one_or_none()
        if row is not None:
            return _job(row)
    raise RuntimeError("Could not resolve a concurrent deduplication change.")
