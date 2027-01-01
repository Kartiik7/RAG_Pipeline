from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast
from uuid import UUID

from pydantic import BaseModel

from rag_platform.core.config import WorkerSettings
from rag_platform.jobs.registry import (
    JobContext,
    JobDefinition,
    JobHandler,
    JobRegistry,
    TransientJobError,
)
from rag_platform.storage.base import BlobStore

if TYPE_CHECKING:
    from qdrant_client import QdrantClient


class DeleteDocumentPayload(BaseModel):
    document_id: UUID


def register_document_jobs(
    registry: JobRegistry,
    store: BlobStore,
    settings: WorkerSettings,
    qdrant_client: QdrantClient,
) -> None:
    async def delete_document(context: JobContext, payload: DeleteDocumentPayload) -> None:
        from rag_platform.indexing.index import delete_document as delete_document_points

        async with context.tenant_transaction() as connection:
            result = await connection.execute(
                "SELECT id, storage_key, collection_name FROM document_versions "
                "WHERE document_id=:document",
                {"document": payload.document_id},
            )
            versions = result.mappings().all()
        collections = {str(row["collection_name"]) for row in versions if row["collection_name"]}
        collections.add(settings.qdrant_collection_alias)
        for collection in collections:
            try:
                exists = await asyncio.to_thread(qdrant_client.collection_exists, collection)
                if exists:
                    await asyncio.to_thread(
                        delete_document_points,
                        qdrant_client,
                        collection,
                        context.tenant_id,
                        payload.document_id,
                    )
            except Exception:
                raise TransientJobError("index_unavailable") from None
        async with context.tenant_transaction() as connection:
            for version in versions:
                key = str(version["storage_key"])
                await store.delete(key)
                await connection.execute(
                    "DELETE FROM stored_blobs WHERE storage_key=:key", {"key": key}
                )
            await connection.execute(
                "DELETE FROM documents WHERE id=:document", {"document": payload.document_id}
            )

    registry.register(
        "document.delete",
        JobDefinition(
            DeleteDocumentPayload,
            timeout_seconds=120,
            max_attempts=3,
            handler=cast(JobHandler, delete_document),
        ),
    )
