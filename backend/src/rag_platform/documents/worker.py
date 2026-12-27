from typing import cast

from pydantic import BaseModel

from rag_platform.jobs.registry import JobContext, JobDefinition, JobHandler, JobRegistry
from rag_platform.storage.base import BlobStore


class DeleteDocumentPayload(BaseModel):
    document_id: str


def register_document_jobs(registry: JobRegistry, store: BlobStore) -> None:
    async def delete_document(context: JobContext, payload: DeleteDocumentPayload) -> None:
        async with context.tenant_transaction() as connection:
            result = await connection.execute(
                "SELECT id, storage_key FROM document_versions WHERE document_id=:document",
                {"document": payload.document_id},
            )
            versions = result.mappings().all()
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
