from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.dependencies import TenantContext
from rag_platform.db.transactions import tenant_transaction
from rag_platform.retrieval.search import PointCandidate
from rag_platform.retrieval.types import IndexMismatch, RetrievalChunk


async def hydrate_candidates(
    engine: AsyncEngine,
    context: TenantContext,
    candidates: Sequence[PointCandidate],
    *,
    model_name: str,
    model_revision: str,
    model_dimension: int,
    collection: str,
) -> list[RetrievalChunk]:
    if not candidates:
        return []
    by_id = {str(candidate.payload.get("chunk_id", "")): candidate for candidate in candidates}
    try:
        chunk_ids = [UUID(value) for value in by_id if value]
    except ValueError:
        chunk_ids = []
    if not chunk_ids:
        return []
    statement = """SELECT c.id AS chunk_id,c.document_id,c.version_id,c.text,c.token_count,
                  c.page_start,c.page_end,c.section_path,d.title,v.version_number,v.tenant_id,
                  v.embedding_model,v.embedding_revision,v.embedding_dimension,v.collection_name
           FROM chunks c
           JOIN documents d ON d.id=c.document_id
           JOIN document_versions v ON v.id=c.version_id AND v.document_id=c.document_id
           WHERE c.id = ANY(:chunk_ids) AND c.tenant_id=:tenant AND d.tenant_id=:tenant
             AND v.tenant_id=:tenant AND d.deleted_at IS NULL AND d.active_version_id=v.id
             AND v.status='ready'"""
    async with tenant_transaction(engine, context.tenant_id, context.user_id) as connection:
        result = await connection.execute(
            statement,
            {"chunk_ids": chunk_ids, "tenant": context.tenant_id},
        )
        rows = {str(row["chunk_id"]): row for row in result.mappings().all()}
    hydrated: list[RetrievalChunk] = []
    for candidate in candidates:
        chunk_id = str(candidate.payload.get("chunk_id", ""))
        row: Any = rows.get(chunk_id)
        if row is None or candidate.payload.get("tenant_id") != str(row["tenant_id"]):
            continue
        if (
            row["embedding_model"] != model_name
            or row["embedding_revision"] != model_revision
            or int(row["embedding_dimension"]) != model_dimension
            or row["collection_name"] != collection
        ):
            raise IndexMismatch()
        expected_ids = {
            "document_id": str(row["document_id"]),
            "version_id": str(row["version_id"]),
            "chunk_id": str(row["chunk_id"]),
        }
        if any(candidate.payload.get(key) != value for key, value in expected_ids.items()):
            continue
        hydrated.append(
            RetrievalChunk(
                chunk_id=row["chunk_id"],
                document_id=row["document_id"],
                document_title=str(row["title"]),
                version_number=int(row["version_number"]),
                page_start=int(row["page_start"]),
                page_end=int(row["page_end"]),
                section_path=list(row["section_path"] or []),
                text=str(row["text"]),
                token_count=int(row["token_count"]),
            )
        )
    return hydrated
