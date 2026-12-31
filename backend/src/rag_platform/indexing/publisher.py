from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import UnexpectedResponse
from sqlalchemy.exc import DBAPIError

from rag_platform.core.config import WorkerSettings
from rag_platform.indexing.embeddings import Embedder, EmbeddingFailure, load_embedder
from rag_platform.indexing.index import (
    IndexCapacity,
    IndexFailure,
    IndexUnavailable,
    check_capacity,
    collection_name,
    count_version,
    delete_version,
    ensure_collection,
    set_version_searchable,
    upsert_chunks,
    verify_server_capability,
)
from rag_platform.jobs.registry import JobContext, PermanentJobError, TransientJobError

logger = logging.getLogger("rag_platform.indexing")


def make_qdrant_client(settings: WorkerSettings) -> QdrantClient:
    key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    try:
        return QdrantClient(
            url=settings.qdrant_url,
            api_key=key,
            timeout=settings.qdrant_timeout_seconds,
        )
    except Exception:
        raise IndexUnavailable() from None


async def _qdrant_call(operation: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return await asyncio.to_thread(operation, *args, **kwargs)
    except (IndexCapacity, IndexFailure, IndexUnavailable):
        raise
    except UnexpectedResponse as exc:
        if exc.status_code is not None and 400 <= exc.status_code < 500:
            raise IndexFailure() from None
        raise IndexUnavailable() from None
    except Exception:
        raise IndexUnavailable() from None


async def _retire_superseded(
    context: JobContext,
    client: QdrantClient,
    collection: str,
    document_id: UUID,
    tenant_id: UUID,
    *,
    timeout: int,
) -> None:
    async with context.tenant_transaction() as connection:
        rows = (
            (
                await connection.execute(
                    "SELECT id FROM document_versions WHERE document_id=:document "
                    "AND tenant_id=:tenant AND status='superseded'",
                    {"document": document_id, "tenant": tenant_id},
                )
            )
            .scalars()
            .all()
        )
    for old_id in rows:
        await _qdrant_call(delete_version, client, collection, tenant_id, old_id)
        async with context.tenant_transaction() as connection:
            await connection.execute(
                "DELETE FROM chunks WHERE tenant_id=:tenant AND version_id=:version",
                {"tenant": tenant_id, "version": old_id},
            )


async def publish_chunked_version(
    context: JobContext,
    *,
    document_id: UUID,
    version_id: UUID,
    settings: WorkerSettings,
    client: QdrantClient,
    embedder: Embedder | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> None:
    physical_collection = collection_name(
        embedder.model_name if embedder else settings.embedding_model
    )
    try:
        embedder = embedder or load_embedder(settings)
        physical_collection = collection_name(embedder.model_name)
        async with context.tenant_transaction() as connection:
            version = (
                (
                    await connection.execute(
                        "SELECT v.status,d.deleted_at FROM document_versions v "
                        "JOIN documents d ON d.id=v.document_id "
                        "WHERE v.id=:version AND v.document_id=:document FOR UPDATE OF v,d",
                        {"version": version_id, "document": document_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
            if version is None or version["deleted_at"] is not None:
                return
            status = str(version["status"])

        if status == "ready":
            await _retire_superseded(
                context,
                client,
                physical_collection,
                document_id,
                context.tenant_id,
                timeout=settings.qdrant_timeout_seconds,
            )
            return
        if status not in {"chunked", "processing"}:
            return

        async with context.tenant_transaction() as connection:
            result = await connection.execute(
                "SELECT id,chunk_index,text FROM chunks "
                "WHERE tenant_id=:tenant AND document_id=:document AND version_id=:version "
                "ORDER BY chunk_index",
                {"tenant": context.tenant_id, "document": document_id, "version": version_id},
            )
            chunks = result.mappings().all()
        if not chunks:
            raise PermanentJobError("empty_content")
        chunk_ids = [UUID(str(row["id"])) for row in chunks]
        chunk_indexes = [int(row["chunk_index"]) for row in chunks]
        texts = [str(row["text"]) for row in chunks]
        vectors = await asyncio.to_thread(embedder.embed, texts)
        if vectors.dimension != embedder.dimension:
            raise IndexFailure()

        await _qdrant_call(
            verify_server_capability, client, timeout=settings.qdrant_timeout_seconds
        )
        await _qdrant_call(
            ensure_collection,
            client,
            name=physical_collection,
            alias=settings.qdrant_collection_alias,
            dimension=vectors.dimension,
            timeout=settings.qdrant_timeout_seconds,
        )
        await _qdrant_call(
            check_capacity, client, physical_collection, settings.index_max_points, len(chunks)
        )
        await _qdrant_call(
            upsert_chunks,
            client,
            collection=physical_collection,
            tenant_id=context.tenant_id,
            document_id=document_id,
            version_id=version_id,
            chunk_ids=chunk_ids,
            chunk_indexes=chunk_indexes,
            texts=texts,
            embeddings=vectors,
            batch_size=settings.index_upsert_batch,
            timeout=settings.qdrant_timeout_seconds,
        )
        if checkpoint:
            checkpoint("after_upsert")
        point_count = await _qdrant_call(
            count_version, client, physical_collection, context.tenant_id, version_id
        )
        if point_count != len(chunks):
            raise IndexUnavailable()
        if checkpoint:
            checkpoint("after_count_verification")
        await _qdrant_call(
            set_version_searchable,
            client,
            physical_collection,
            context.tenant_id,
            version_id,
            True,
        )
        if checkpoint:
            checkpoint("after_searchable")

        async with context.tenant_transaction() as connection:
            row = (
                (
                    await connection.execute(
                        "SELECT v.id,v.status,d.active_version_id,d.deleted_at "
                        "FROM document_versions v JOIN documents d ON d.id=v.document_id "
                        "WHERE v.id=:version AND v.document_id=:document "
                        "FOR UPDATE OF v,d",
                        {"version": version_id, "document": document_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None or row["deleted_at"] is not None:
                await _qdrant_call(
                    delete_version, client, physical_collection, context.tenant_id, version_id
                )
                return
            previous_id = row["active_version_id"]
            await connection.execute(
                "UPDATE document_versions SET status='ready',failure_code=NULL,"
                "embedding_model=:model,embedding_revision=:revision,embedding_dimension=:dimension,"
                "collection_name=:collection,indexed_at=now(),updated_at=now() WHERE id=:version",
                {
                    "model": vectors.model_name,
                    "revision": vectors.revision,
                    "dimension": vectors.dimension,
                    "collection": physical_collection,
                    "version": version_id,
                },
            )
            await connection.execute(
                "UPDATE documents SET active_version_id=:version,updated_at=now() "
                "WHERE id=:document",
                {"version": version_id, "document": document_id},
            )
            if previous_id is not None and previous_id != version_id:
                await connection.execute(
                    "UPDATE document_versions SET status='superseded',updated_at=now() "
                    "WHERE id=:previous AND document_id=:document",
                    {"previous": previous_id, "document": document_id},
                )
        if checkpoint:
            checkpoint("after_activation")

        await _retire_superseded(
            context,
            client,
            physical_collection,
            document_id,
            context.tenant_id,
            timeout=settings.qdrant_timeout_seconds,
        )
        if checkpoint:
            checkpoint("after_retirement")
    except EmbeddingFailure as exc:
        failed = await _fail_version(context, version_id, "embedding_failed")
        if failed:
            try:
                await _qdrant_call(
                    delete_version, client, physical_collection, context.tenant_id, version_id
                )
            except (IndexFailure, IndexUnavailable):
                pass
        raise PermanentJobError("embedding_failed") from exc
    except IndexCapacity as exc:
        failed = await _fail_version(context, version_id, "index_capacity")
        if failed:
            try:
                await _qdrant_call(
                    delete_version, client, physical_collection, context.tenant_id, version_id
                )
            except (IndexFailure, IndexUnavailable):
                pass
        raise PermanentJobError("index_capacity") from exc
    except IndexFailure as exc:
        failed = await _fail_version(context, version_id, "index_failed")
        if failed:
            try:
                await _qdrant_call(
                    delete_version, client, physical_collection, context.tenant_id, version_id
                )
            except (IndexFailure, IndexUnavailable):
                pass
        raise PermanentJobError("index_failed") from exc
    except IndexUnavailable as exc:
        if context.attempt >= 3:
            failed = await _fail_version(context, version_id, "index_unavailable")
            if failed:
                try:
                    await _qdrant_call(
                        delete_version, client, physical_collection, context.tenant_id, version_id
                    )
                except (IndexFailure, IndexUnavailable):
                    pass
            raise PermanentJobError("index_unavailable") from exc
        raise TransientJobError("index_unavailable") from exc
    except DBAPIError:
        raise


async def _fail_version(context: JobContext, version_id: UUID, code: str) -> bool:
    async with context.tenant_transaction() as connection:
        result = await connection.execute(
            "UPDATE document_versions SET status='failed',failure_code=:code,updated_at=now() "
            "WHERE id=:version AND status<>'ready'",
            {"code": code, "version": version_id},
        )
        return int(result.rowcount) == 1
