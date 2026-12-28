"""Re-enqueue one document version using its tenant-scoped identifiers."""

from __future__ import annotations

import asyncio
import sys
from uuid import UUID, uuid4

from pydantic import ValidationError

from rag_platform.core.config import Settings
from rag_platform.core.request_context import request_id_var
from rag_platform.db.engine import create_database_engine
from rag_platform.db.transactions import tenant_transaction
from rag_platform.ingestion.contracts import IngestPayload
from rag_platform.jobs.enqueue import enqueue_job
from rag_platform.jobs.registry import JobDefinition, JobRegistry
from rag_platform.jobs.wake import wake_worker


async def reingest(tenant_id: UUID, version_id: UUID) -> bool:
    settings = Settings()
    engine = create_database_engine(settings)
    if engine is None:
        raise RuntimeError("DATABASE_URL is required.")
    registry = JobRegistry()
    registry.register(
        "document.ingest",
        JobDefinition(IngestPayload, timeout_seconds=420, max_attempts=3),
    )
    request_id_token = request_id_var.set(uuid4().hex)
    try:
        async with tenant_transaction(engine, tenant_id, None) as connection:
            result = await connection.execute(
                "SELECT id,document_id FROM document_versions WHERE id=:version",
                {"version": version_id},
            )
            row = result.mappings().one_or_none()
            if row is None:
                return False
            await enqueue_job(
                connection,
                tenant_id,
                "document.ingest",
                IngestPayload(document_id=row["document_id"], version_id=version_id),
                dedupe_key=str(version_id),
                registry=registry,
            )
        if settings.worker_wake_address:
            await wake_worker(settings.worker_wake_address)
        return True
    finally:
        request_id_var.reset(request_id_token)
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 2:
        print("Usage: python scripts/reingest_version.py TENANT_UUID VERSION_UUID", file=sys.stderr)
        return 2
    try:
        tenant_id, version_id = (UUID(value) for value in arguments)
        found = asyncio.run(reingest(tenant_id, version_id))
    except (ValueError, ValidationError):
        print("Tenant and version IDs must be valid UUIDs.", file=sys.stderr)
        return 2
    if not found:
        print("Version was not found in that tenant.", file=sys.stderr)
        return 1
    print("Ingestion job queued.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
