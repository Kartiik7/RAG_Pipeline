from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from qdrant_client import QdrantClient
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.db.transactions import tenant_transaction
from rag_platform.indexing.index import IndexUnavailable, delete_version


async def reconcile_index(
    engine: AsyncEngine,
    client: QdrantClient,
    collection: str | list[str],
    *,
    now: datetime | None = None,
    grace_hours: int = 24,
    deletion_ceiling: int = 500,
    page_size: int = 256,
) -> dict[str, int | bool]:
    if grace_hours <= 0 or deletion_ceiling <= 0 or page_size <= 0:
        raise ValueError("Index reconciliation settings must be positive.")
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=grace_hours)
    collection_names = [collection] if isinstance(collection, str) else collection
    groups: dict[tuple[str, UUID, UUID], int] = defaultdict(int)
    try:
        for collection_name in collection_names:
            offset: Any = None
            while True:
                points, offset = client.scroll(
                    collection_name=collection_name,
                    limit=page_size,
                    offset=offset,
                    with_payload=["tenant_id", "version_id", "indexed_at"],
                    with_vectors=False,
                )
                for point in points:
                    payload = point.payload or {}
                    try:
                        tenant_id = UUID(str(payload["tenant_id"]))
                        version_id = UUID(str(payload["version_id"]))
                        indexed_at = datetime.fromisoformat(str(payload["indexed_at"]))
                        if indexed_at.tzinfo is None:
                            indexed_at = indexed_at.replace(tzinfo=UTC)
                    except (KeyError, TypeError, ValueError):
                        continue
                    if indexed_at <= cutoff:
                        groups[(collection_name, tenant_id, version_id)] += 1
                if offset is None:
                    break
    except Exception:
        raise IndexUnavailable() from None

    stale: list[tuple[str, UUID, UUID]] = []
    checked_versions: dict[tuple[UUID, UUID], tuple[bool, bool]] = {}
    for collection_name, tenant_id, version_id in groups:
        key = (tenant_id, version_id)
        if key in checked_versions:
            absent, retired = checked_versions[key]
            if absent or retired:
                stale.append((collection_name, tenant_id, version_id))
            continue
        async with tenant_transaction(engine, tenant_id) as connection:
            result = await connection.execute(
                "SELECT v.status,d.deleted_at FROM document_versions v "
                "JOIN documents d ON d.id=v.document_id "
                "WHERE v.id=:version AND v.tenant_id=:tenant",
                {"version": version_id, "tenant": tenant_id},
            )
            row = result.mappings().one_or_none()
        if row is None:
            checked_versions[key] = (True, True)
            stale.append((collection_name, tenant_id, version_id))
        elif row["deleted_at"] is not None or row["status"] in {"failed", "superseded"}:
            checked_versions[key] = (False, True)
            stale.append((collection_name, tenant_id, version_id))
        else:
            checked_versions[key] = (False, False)

    missing = sum(absent for absent, _retired in checked_versions.values())
    if checked_versions and missing * 2 > len(checked_versions):
        return {
            "groups_checked": len(groups),
            "groups_stale": len(stale),
            "points_removed": 0,
            "report_only": True,
            "ceiling_exceeded": False,
        }
    stale_points = sum(groups[group] for group in stale)
    if stale_points > deletion_ceiling:
        return {
            "groups_checked": len(groups),
            "groups_stale": len(stale),
            "points_removed": 0,
            "report_only": True,
            "ceiling_exceeded": True,
        }
    for collection_name, tenant_id, version_id in stale:
        try:
            await asyncio.to_thread(delete_version, client, collection_name, tenant_id, version_id)
        except Exception:
            raise IndexUnavailable() from None
    return {
        "groups_checked": len(groups),
        "groups_stale": len(stale),
        "points_removed": stale_points,
        "report_only": False,
        "ceiling_exceeded": False,
    }
